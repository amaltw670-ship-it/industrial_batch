import os
import cv2
import numpy as np
import onnxruntime as ort
import time
import json
import argparse
import socket
from pathlib import Path


MODEL_PATH = Path(os.environ.get(
    "EDGE_MODEL_PATH", str(Path(__file__).with_name("yolo11n.onnx"))
))


CONF_THRESHOLD = 0.25
IOU_THRESHOLD = 0.50
BOTTLE_CLASS_ID = 39


class EdgeDetector:

    def __init__(self):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2

        self.session = ort.InferenceSession(
            str(MODEL_PATH),
            sess_options=options,
            providers=["CPUExecutionProvider"]
        )

        model_input = self.session.get_inputs()[0]
        self.input_name = model_input.name

        self.height = (
            model_input.shape[2]
            if isinstance(model_input.shape[2], int)
            else 640
        )

        self.width = (
            model_input.shape[3]
            if isinstance(model_input.shape[3], int)
            else 640
        )

    def preprocess(self, frame):
        h, w = frame.shape[:2]

        scale = min(
            self.width / w,
            self.height / h
        )

        nw = round(w * scale)
        nh = round(h * scale)

        resized = cv2.resize(frame, (nw, nh))

        canvas = np.full(
            (self.height, self.width, 3),
            114,
            dtype=np.uint8
        )

        x = (self.width - nw) // 2
        y = (self.height - nh) // 2

        canvas[y:y+nh, x:x+nw] = resized

        rgb = cv2.cvtColor(
            canvas, cv2.COLOR_BGR2RGB
        )

        tensor = rgb.astype(np.float32) / 255.0
        tensor = tensor.transpose(2, 0, 1)[None]

        return np.ascontiguousarray(tensor)



    def detect(self, frame, expected_count):
        start = time.perf_counter()

        tensor = self.preprocess(frame)

        inference_start = time.perf_counter()

        output = self.session.run(
            None,
            {self.input_name: tensor}
        )[0]

        inference_ms = (
            time.perf_counter() - inference_start
        ) * 1000

        predictions = output[0]

        if predictions.shape[0] == 84:
            predictions = predictions.T

        if predictions.shape[1] != 84:
            raise RuntimeError(
                f"Unexpected output shape: {output.shape}"
            )

        boxes = []
        scores = []

        for prediction in predictions:
            class_scores = prediction[4:]
            class_id = int(np.argmax(class_scores))
            confidence = float(class_scores[class_id])

            if class_id != BOTTLE_CLASS_ID:
                continue

            if confidence < CONF_THRESHOLD:
                continue

            cx, cy, w, h = prediction[:4]

            boxes.append([
                float(cx - w / 2),
                float(cy - h / 2),
                float(w),
                float(h)
            ])

            scores.append(confidence)

        if boxes:
            indices = cv2.dnn.NMSBoxes(
                boxes,
                scores,
                CONF_THRESHOLD,
                IOU_THRESHOLD
            )

            indices = np.array(
                indices, dtype=int
            ).reshape(-1)
        else:
            indices = []

        confidences = [
            scores[i] for i in indices
        ]

        count = len(confidences)

        return {
            "device_id": socket.gethostname(),
            "processing": "edge",
            "model": "yolo11n.onnx",
            "product_class": "bottle",
            "expected_count": expected_count,
            "detected_count": count,
            "missing_count": max(
                expected_count - count, 0
            ),
            "extra_count": max(
                count - expected_count, 0
            ),
            "status": (
                "PASS" if count == expected_count
                else "FAIL"
            ),
            "mean_confidence": (
                round(float(np.mean(confidences)), 4)
                if confidences else None
            ),
            "min_confidence": (
                round(min(confidences), 4)
                if confidences else None
            ),
            "inference_ms": round(inference_ms, 2),
            "edge_processing_ms": round(
                (time.perf_counter() - start) * 1000,
                2
            )
        }





def capture_frame():
    camera = cv2.VideoCapture(0, cv2.CAP_V4L2)

    try:
        if not camera.isOpened():
            raise RuntimeError("Camera unavailable")

        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

        frame = None

        for _ in range(10):
            success, image = camera.read()
            if success:
                frame = image

        if frame is None:
            raise RuntimeError("Frame capture failed")

        return frame

    finally:
        camera.release()



if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--expected", type=int, default=3
    )

    args = parser.parse_args()

    if args.expected < 1:
        parser.error("Expected count must be positive")

    print("Loading edge model...")
    detector = EdgeDetector()

    print("Capturing live camera frame...")
    frame = capture_frame()

    cv2.imwrite("captured_batch.jpg", frame)

    print("Running local inference...")
    result = detector.detect(frame, args.expected)

    print(json.dumps(result, indent=2))
