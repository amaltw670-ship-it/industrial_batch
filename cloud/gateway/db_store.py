import os
import psycopg
from psycopg.types.json import Jsonb
from uuid import UUID

def connect():
    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=5432,
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        sslmode="verify-full",
        sslrootcert=os.environ["DB_SSLROOTCERT"],
        sslcert=os.environ["DB_SSLCERT"],
        sslkey=os.environ["DB_SSLKEY"],
        channel_binding="require",
        connect_timeout=2,
        options="-c statement_timeout=1500"
    )


def save_inspection(result):
    batch_id = UUID(str(result["batch_id"]))
    station_id = result.get("station_id") or "station-01"

    fields = (
        "timestamp", "expected_count", "detected_count",
        "decision", "mode", "route", "server_id",
        "mean_confidence", "cpu_percent", "ram_percent",
        "temperature_c", "total_ms", "end_to_end_ms",
        "budget_met"
    )

    with connect() as conn:
        conn.execute(
            """
            INSERT INTO stations(station_id)
            VALUES (%s)
            ON CONFLICT DO NOTHING
            """,
            (station_id,)
        )

        conn.execute(
            """
            INSERT INTO inspections (
                batch_id, station_id,
                timestamp, expected_count, detected_count,
                decision, mode, route, server_id,
                mean_confidence, cpu_percent, ram_percent,
                temperature_c, total_ms, end_to_end_ms,
                budget_met, raw_result
            )
            VALUES (
                %s,%s,%s,%s,%s,%s,%s,%s,%s,
                %s,%s,%s,%s,%s,%s,%s,%s
            )
            ON CONFLICT (batch_id) DO NOTHING
            """,
            (
                batch_id,
                station_id,
                *(result.get(key) for key in fields),
                Jsonb(result)
            )
        )


def load_recent():
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT raw_result
            FROM inspections
            ORDER BY received_at DESC
            LIMIT 100
            """
        ).fetchall()

        return [row[0] for row in rows]
