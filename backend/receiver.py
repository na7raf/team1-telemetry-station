"""MQTT telemetry subscriber: validates packets, writes CSV backup, and inserts into MySQL."""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import mysql.connector
from mysql.connector import Error as MySQLError
import paho.mqtt.client as mqtt

from db_config import DEFAULT_CSV_PATH, get_db_config

DEFAULT_BROKER = "broker.hivemq.com"
DEFAULT_PORT = 1883
DEFAULT_TOPIC = "team1/telemetry/weather"

REQUIRED_NUMERIC_FIELDS = ("temp_c", "pressure_hpa", "humidity_pct", "altitude_m")
CSV_HEADERS = [
    "device_id",
    "temp_c",
    "pressure_hpa",
    "humidity_pct",
    "altitude_m",
    "recorded_at",
]

INSERT_SQL = (
    "INSERT INTO telemetry_readings "
    "(device_id, temp_c, pressure_hpa, humidity_pct, altitude_m) "
    "VALUES (%s, %s, %s, %s, %s)"
)


def create_mqtt_client(client_id: str) -> mqtt.Client:
    """Create a paho-mqtt client compatible with both v1 and v2 APIs."""
    if hasattr(mqtt, "CallbackAPIVersion"):
        return mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
    return mqtt.Client(client_id=client_id)


def _is_valid_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def validate_packet(payload_bytes: bytes) -> dict[str, Any]:
    """Decode and validate an incoming telemetry JSON packet against schema.sql constraints."""
    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid JSON payload: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("JSON payload must be an object")

    device_id = data.get("device_id")
    if not isinstance(device_id, str) or not device_id.strip():
        raise ValueError("device_id must be a non-empty string")
    device_id = device_id.strip()
    if len(device_id) > 64:
        raise ValueError("device_id exceeds VARCHAR(64) limit")

    cleaned: dict[str, Any] = {"device_id": device_id}
    for field in REQUIRED_NUMERIC_FIELDS:
        val = data.get(field)
        if not _is_valid_number(val):
            raise ValueError(f"{field} must be a finite number")
        cleaned[field] = round(float(val), 2)

    if not (0.0 <= cleaned["humidity_pct"] <= 100.0):
        raise ValueError(f"humidity_pct out of range [0, 100]: {cleaned['humidity_pct']}")
    if cleaned["pressure_hpa"] <= 0.0:
        raise ValueError(f"pressure_hpa must be > 0: {cleaned['pressure_hpa']}")

    return cleaned


def append_csv_backup(csv_path: Path, packet: dict[str, Any]) -> None:
    """Append a validated telemetry packet to the CSV backup file."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not csv_path.exists() or csv_path.stat().st_size == 0
    recorded_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    with csv_path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(CSV_HEADERS)
        writer.writerow(
            [
                packet["device_id"],
                f"{packet['temp_c']:.2f}",
                f"{packet['pressure_hpa']:.2f}",
                f"{packet['humidity_pct']:.2f}",
                f"{packet['altitude_m']:.2f}",
                recorded_at,
            ]
        )


class TelemetryIngestor:
    """Handles MySQL connection lifecycle, CSV backup, and packet persistence."""

    def __init__(self, csv_path: Path) -> None:
        self.csv_path = csv_path
        self.db_config = get_db_config()
        self.conn: mysql.connector.MySQLConnection | None = None
        self.inserted_count = 0

    def connect_db(self) -> None:
        """Open a fresh MySQL connection."""
        if self.conn is not None and self.conn.is_connected():
            return
        self.conn = mysql.connector.connect(**self.db_config)
        self.conn.autocommit = True

    def close_db(self) -> None:
        """Close the MySQL connection if open."""
        if self.conn is not None:
            try:
                if self.conn.is_connected():
                    self.conn.close()
            except MySQLError:
                pass
            finally:
                self.conn = None

    def handle_payload(self, payload_bytes: bytes) -> None:
        """Validate one MQTT payload, back up to CSV, and insert into MySQL."""
        try:
            packet = validate_packet(payload_bytes)
        except ValueError as exc:
            print(f"[warn] dropped invalid packet: {exc}", flush=True)
            return

        append_csv_backup(self.csv_path, packet)

        values = (
            packet["device_id"],
            packet["temp_c"],
            packet["pressure_hpa"],
            packet["humidity_pct"],
            packet["altitude_m"],
        )

        for attempt in range(2):
            try:
                self.connect_db()
                assert self.conn is not None
                cursor = self.conn.cursor()
                try:
                    cursor.execute(INSERT_SQL, values)
                finally:
                    cursor.close()
                self.inserted_count += 1
                print(
                    f"[ok] inserted into telemetry_readings "
                    f"(#{self.inserted_count}: {packet['device_id']} "
                    f"T={packet['temp_c']}C P={packet['pressure_hpa']}hPa "
                    f"H={packet['humidity_pct']}% Alt={packet['altitude_m']}m)",
                    flush=True,
                )
                return
            except MySQLError as exc:
                self.close_db()
                if attempt == 0:
                    continue
                print(f"[error] MySQL insert failed: {exc}", file=sys.stderr, flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Telemetry MQTT receiver and MySQL ingestor")
    parser.add_argument("--broker", default=DEFAULT_BROKER)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--topic", default=DEFAULT_TOPIC)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV_PATH)
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Optional run duration in seconds (0 = run until Ctrl+C).",
    )
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)

    args = parse_args()
    ingestor = TelemetryIngestor(csv_path=args.csv)

    try:
        ingestor.connect_db()
        print(
            f"[ok] connected to MySQL ({ingestor.db_config['host']}:{ingestor.db_config['port']}/"
            f"{ingestor.db_config['database']})",
            flush=True,
        )
    except MySQLError as exc:
        print(f"[error] initial MySQL connection failed: {exc}", file=sys.stderr, flush=True)
        return 1

    client_id = f"telemetry-receiver-{random.randint(1000, 9999)}"
    client = create_mqtt_client(client_id)

    def on_connect(
        mqtt_client: mqtt.Client,
        _userdata: Any,
        _flags: Any,
        reason_code: Any,
        _properties: Any = None,
    ) -> None:
        code = getattr(reason_code, "value", reason_code)
        if code == 0:
            mqtt_client.subscribe(args.topic, qos=0)
            print(f"[ok] subscribed to {args.broker}:{args.port} topic '{args.topic}'", flush=True)
        else:
            print(f"[warn] MQTT connection returned code={reason_code}", flush=True)

    def on_message(_mqtt_client: mqtt.Client, _userdata: Any, msg: mqtt.MQTTMessage) -> None:
        ingestor.handle_payload(msg.payload)

    client.on_connect = on_connect
    client.on_message = on_message

    running = {"active": True}

    def stop_handler(_signum: int, _frame: Any) -> None:
        running["active"] = False

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)

    client.connect(args.broker, args.port, keepalive=60)
    client.loop_start()

    start_time = time.monotonic()
    try:
        while running["active"]:
            if args.duration > 0 and (time.monotonic() - start_time) >= args.duration:
                break
            time.sleep(0.25)
    finally:
        client.loop_stop()
        client.disconnect()
        ingestor.close_db()
        print(f"[info] receiver stopped. Total rows inserted: {ingestor.inserted_count}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
