import argparse
import csv
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import psutil
import requests

from edge_detector import EdgeDetector, capture_frame


CLOUD_URL = os.environ["CLOUD_URL"].rstrip("/")
_cloud_endpoint = urlsplit(CLOUD_URL)
if (_cloud_endpoint.scheme != "https" or not _cloud_endpoint.hostname
        or _cloud_endpoint.username or _cloud_endpoint.password
        or _cloud_endpoint.query or _cloud_endpoint.fragment):
    raise ValueError("CLOUD_URL must be an HTTPS endpoint without credentials")

CPU_THRESHOLD = 90
RAM_THRESHOLD = 80
CONF_THRESHOLD = 0.85
BUDGET_MS = 7000
PROBE_CACHE_SECONDS = 60

LOG_FILE = Path(__file__).with_name("results.csv")


class AdaptiveOffloading:

    def __init__(self):
        self.detector = None
        self.http = requests.Session()
        token = Path(os.environ["INFERENCE_TOKEN_FILE"]).read_text().strip()
        self.http.headers.update({
            "Authorization": "Bearer " + token
        })


        self.last_probe_time = None
        self.cloud_available = False
        self.network_latency_ms = None
        self.last_cloud_ms = None

    def get_resources(self):
        try:
            temperature = float(
                Path(
                    "/sys/class/thermal/"
                    "thermal_zone0/temp"
                ).read_text()
            ) / 1000
        except (OSError, ValueError):
            temperature = None

        return {
            "cpu_percent": psutil.cpu_percent(
                interval=0.1
            ),
            "ram_percent": psutil.virtual_memory().percent,
            "temperature_c": temperature
        }

    def probe_cloud(self, remaining_ms):

        now = time.monotonic()

        if self.last_probe_time is not None:
            age = now - self.last_probe_time

            cache_duration = (
                PROBE_CACHE_SECONDS
                if self.cloud_available else 5
            )

            if age < cache_duration:
                return self.cloud_available

        if remaining_ms < 1000:
            return False

        start = time.perf_counter()

        try:
            timeout = min(
                2.0, remaining_ms / 2000
            )

            response = self.http.get(
                f"{CLOUD_URL}/health",
                timeout=(timeout, timeout)
            )

            response.raise_for_status()

            health = response.json()

            self.cloud_available = (
                health.get("status") == "healthy"
                and health.get("model_loaded") is True
            )

            self.network_latency_ms = (
                time.perf_counter() - start
            ) * 1000

        except (requests.RequestException, ValueError):
            self.cloud_available = False
            self.network_latency_ms = None

        self.last_probe_time = time.monotonic()

        return self.cloud_available


    def estimate_cloud_ms(self):

        if self.last_cloud_ms is not None:
            return self.last_cloud_ms * 1.2

        return (
            (self.network_latency_ms or 0)
            + 3000
        )

    def run_edge(self, frame, expected_count):

        if self.detector is None:
            self.detector = EdgeDetector()

        return self.detector.detect(
            frame, expected_count
        )

    def run_cloud(
        self,
        frame,
        expected_count,
        station_id,
        batch_id,
        remaining_ms
    ):

        start = time.perf_counter()

        success, encoded = cv2.imencode(
            ".jpg",
            frame,
            [cv2.IMWRITE_JPEG_QUALITY, 85]
        )

        if not success:
            raise RuntimeError("JPEG encoding failed")

        remaining_ms -= (
            time.perf_counter() - start
        ) * 1000

        if remaining_ms <= 0:
            raise RuntimeError("Latency budget exhausted")

        response = self.http.post(
            f"{CLOUD_URL}/verify",

            files={
                "file": (
                    "batch.jpg",
                    encoded.tobytes(),
                    "image/jpeg"
                )
            },

            data={
                "expected_count": expected_count,
                "station_id": station_id,
                "batch_id": batch_id
            },

            timeout=(
                min(2.0, remaining_ms / 1000),
                remaining_ms / 1000
            )
        )

        response.raise_for_status()
        result = response.json()

        if (
            result.get("expected_count") != expected_count
            or result.get("station_id") != station_id
            or result.get("batch_id") != batch_id
            or not isinstance(
                result.get("detected_count"), int
            )
            or result.get("status") not in ("PASS", "FAIL")
        ):
            raise RuntimeError("Invalid cloud response")

        self.last_cloud_ms = (
            time.perf_counter() - start
        ) * 1000

        result["cloud_roundtrip_ms"] = round(
            self.last_cloud_ms, 2
        )

        return result



    def verify(
        self,
        frame,
        expected_count,
        station_id,
        batch_id,
        capture_ms,
        mode="adaptive"
    ):

        start = time.perf_counter()

        resources = self.get_resources()

        edge_result = None
        cloud_result = None
        cloud_attempted = False
        cloud_error = ""
        edge_error = ""

        route = "UNDECIDED"
        reason = ""
        uncertain = True



        def remaining():
            return BUDGET_MS - (
                time.perf_counter() - start
            ) * 1000

        def cloud_feasible():

            if not self.probe_cloud(remaining()):
                return False

            return (
                remaining() >= self.estimate_cloud_ms()
            )

        def try_cloud():

            nonlocal cloud_attempted, cloud_error

            cloud_attempted = True

            try:
                return self.run_cloud(
                    frame,
                    expected_count,
                    station_id,
                    batch_id,
                    remaining()
                )

            except (
                requests.RequestException,
                RuntimeError,
                ValueError
            ) as error:

                cloud_error = str(error)
                self.cloud_available = False
                self.last_probe_time = time.monotonic()

                return None

        overloaded = (
            resources["cpu_percent"] >= CPU_THRESHOLD
            or resources["ram_percent"] >= RAM_THRESHOLD
        )

        if mode == "cloud":

            cloud_result = try_cloud()
            route = "DIRECT_CLOUD"
            reason = "Cloud-only baseline"

        elif (
            mode == "adaptive"
            and overloaded
            and cloud_feasible()
        ):

            cloud_result = try_cloud()
            route = "DIRECT_CLOUD"
            reason = "High edge resource usage"

        if cloud_result is None and mode != "cloud":

            try:
                edge_result = self.run_edge(
                    frame, expected_count
                )
            except Exception as error:
                edge_error = str(error)

            route = "EDGE_ONLY"

            if edge_result is not None:

                confidence = edge_result.get(
                    "min_confidence"
                )

                uncertain = (
                    edge_result["detected_count"]
                    != expected_count
                    or confidence is None
                    or confidence < CONF_THRESHOLD
                )

                if uncertain:
                    reason = (
                        "Low confidence or count mismatch"
                    )
                else:
                    reason = "Reliable local result"

            else:
                reason = "Local inference failed"

            if (
                mode == "adaptive"
                and uncertain
                and not cloud_attempted
                and cloud_feasible()
            ):

                cloud_result = try_cloud()

                if cloud_result is not None:
                    route = (
                        "EDGE_CLOUD_REFINEMENT"
                        if edge_result is not None
                        else "CLOUD_FALLBACK"
                    )

            if cloud_result is None:

                if cloud_attempted:
                    route = "EDGE_FALLBACK"

                elif uncertain and mode == "adaptive":
                    reason += (
                        "; cloud unavailable or "
                        "insufficient remaining budget"
                    )

        final = cloud_result or edge_result or {}


        if not final:
            decision = "ERROR"

        elif (
            mode == "adaptive"
            and cloud_result is None
            and uncertain
        ):
            decision = "REVIEW"

        else:
            decision = final["status"]

        total_ms = (
            time.perf_counter() - start
        ) * 1000

        result = {
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            "station_id": station_id,
            "batch_id": batch_id,
            "mode": mode,
            "route": route,
            "reason": reason,

            "expected_count": expected_count,
            "detected_count": final.get(
                "detected_count"
            ),

            "status": final.get("status"),
            "decision": decision,

            "model": final.get("model"),

            "mean_confidence": final.get(
                "mean_confidence"
            ),

            "edge_count": (
                edge_result.get("detected_count")
                if edge_result else None
            ),

            "edge_confidence": (
                edge_result.get("min_confidence")
                if edge_result else None
            ),

            "cloud_count": (
                cloud_result.get("detected_count")
                if cloud_result else None
            ),

            "server_id": (
                cloud_result.get("server_id")
                if cloud_result else None
            ),

            "cpu_percent": resources["cpu_percent"],
            "ram_percent": resources["ram_percent"],
            "temperature_c": resources["temperature_c"],

            "network_latency_ms": self.network_latency_ms,

            "capture_ms": round(capture_ms, 2),

            "edge_processing_ms": (
                edge_result.get("edge_processing_ms")
                if edge_result else None
            ),

            "cloud_inference_ms": (
                cloud_result.get("inference_ms")
                if cloud_result else None
            ),

            "cloud_roundtrip_ms": (
                cloud_result.get("cloud_roundtrip_ms")
                if cloud_result else None
            ),

            "total_ms": round(total_ms, 2),

            "end_to_end_ms": round(
                capture_ms + total_ms, 2
            ),

            "budget_ms": BUDGET_MS,
            "budget_met": total_ms <= BUDGET_MS,
            "cloud_attempted": cloud_attempted,
            "cloud_error": cloud_error,
            "edge_error": edge_error
        }

        self.save_result(result)

        return result
 

    @staticmethod
    def save_result(result):

        new_file = (
            not LOG_FILE.exists()
            or LOG_FILE.stat().st_size == 0
        )

        with LOG_FILE.open(
            "a", newline="", encoding="utf-8"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=list(result.keys())
            )

            if new_file:
                writer.writeheader()

            writer.writerow(result)


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--expected", type=int, default=1
    )

    parser.add_argument(
        "--station", default="station-01"
    )

    parser.add_argument(
        "--mode",
        choices=["adaptive", "edge", "cloud"],
        default="adaptive"
    )

    parser.add_argument(
        "--runs", type=int, default=1
    )

    parser.add_argument(
        "--interval", type=float, default=2
    )

    args = parser.parse_args()

    if not 1 <= args.expected <= 100:
        parser.error("Expected count must be 1-100")

    if args.runs < 1 or args.interval < 0:
        parser.error("Invalid runs or interval")

    system = AdaptiveOffloading()

    for i in range(args.runs):

        print(f"\n=== BATCH {i + 1} ===")

        capture_start = time.perf_counter()

        frame = capture_frame()

        capture_ms = (
            time.perf_counter() - capture_start
        ) * 1000

        result = system.verify(
            frame=frame,
            expected_count=args.expected,
            station_id=args.station,
            batch_id=str(uuid.uuid4()),
            capture_ms=capture_ms,
            mode=args.mode
        )

        print(json.dumps(result, indent=2))

        if i + 1 < args.runs:
            time.sleep(args.interval)





