"""Virtual ESP32 MQTT telemetry simulator for Team 1."""

from __future__ import annotations

import argparse
import json
import math
import random
import signal
import sys
import time
from typing import Any

import paho.mqtt.client as mqtt

DEFAULT_BROKER = "broker.hivemq.com"
DEFAULT_PORT = 1883
DEFAULT_TOPIC = "team1/telemetry/weather"
DEFAULT_DEVICE_ID = "esp32-virtual-01"
DEFAULT_INTERVAL_SEC = 2.0

FLIGHT_PERIOD_SEC = 900.0  # 15-minute ascent/descent cycle
BASE_ALTITUDE_M = 120.0
PEAK_ALTITUDE_M = 3120.0
SEA_LEVEL_PRESSURE_HPA = 1013.25
SEA_LEVEL_TEMP_C = 26.0
LAPSE_RATE_C_PER_M = 0.0065


def create_mqtt_client(client_id: str) -> mqtt.Client:
    """Create a paho-mqtt client compatible with both v1 and v2 APIs."""
    if hasattr(mqtt, "CallbackAPIVersion"):
        return mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
    return mqtt.Client(client_id=client_id)


def simulate_packet(elapsed_sec: float, device_id: str) -> dict[str, Any]:
    """Generate a realistic atmospheric telemetry packet for an ascent/descent profile."""
    phase = (elapsed_sec % FLIGHT_PERIOD_SEC) / FLIGHT_PERIOD_SEC
    altitude_curve = BASE_ALTITUDE_M + (PEAK_ALTITUDE_M - BASE_ALTITUDE_M) * 0.5 * (
        1.0 - math.cos(2.0 * math.pi * phase)
    )
    altitude_m = max(0.0, altitude_curve + random.gauss(0.0, 0.8))

    # Standard barometric formula (matches ISA P0=1013.25 hPa in schema.sql / sketch.ino)
    pressure_base = SEA_LEVEL_PRESSURE_HPA * (1.0 - altitude_m / 44330.0) ** 5.25588
    pressure_hpa = max(10.0, pressure_base + random.gauss(0.0, 0.15))

    # Standard tropospheric lapse rate (~6.5 C per 1000 m)
    temp_c = SEA_LEVEL_TEMP_C - LAPSE_RATE_C_PER_M * altitude_m + random.gauss(0.0, 0.15)

    # Humidity gently decreases with altitude and stays strictly within [0, 100]
    humidity_pct = max(5.0, min(95.0, 62.0 - 0.006 * altitude_m + random.gauss(0.0, 0.8)))

    return {
        "device_id": device_id,
        "temp_c": round(temp_c, 2),
        "pressure_hpa": round(pressure_hpa, 2),
        "humidity_pct": round(humidity_pct, 2),
        "altitude_m": round(altitude_m, 2),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Virtual ESP32 MQTT telemetry publisher")
    parser.add_argument("--broker", default=DEFAULT_BROKER)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--topic", default=DEFAULT_TOPIC)
    parser.add_argument("--device-id", default=DEFAULT_DEVICE_ID)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SEC)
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
    client_id = f"{args.device_id}-sim-{random.randint(1000, 9999)}"
    client = create_mqtt_client(client_id)

    connected_flag = {"connected": False}

    def on_connect(_client: mqtt.Client, _userdata: Any, _flags: Any, reason_code: Any, _properties: Any = None) -> None:
        code = getattr(reason_code, "value", reason_code)
        if code == 0:
            connected_flag["connected"] = True
            print(f"[ok] connected to MQTT broker {args.broker}:{args.port}", flush=True)
        else:
            print(f"[warn] MQTT connection returned code={reason_code}", flush=True)

    client.on_connect = on_connect

    running = {"active": True}

    def stop_handler(_signum: int, _frame: Any) -> None:
        running["active"] = False

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)

    print(f"[info] connecting to {args.broker}:{args.port} (topic: {args.topic})...", flush=True)
    client.connect(args.broker, args.port, keepalive=60)
    client.loop_start()

    # Wait briefly for initial CONNACK so the first packet doesn't drop before connect completes
    wait_start = time.monotonic()
    while not connected_flag["connected"] and running["active"] and (time.monotonic() - wait_start) < 10.0:
        time.sleep(0.1)

    start_time = time.monotonic()
    next_tick = start_time
    sent_count = 0

    try:
        while running["active"]:
            now = time.monotonic()
            if args.duration > 0 and (now - start_time) >= args.duration:
                break

            packet = simulate_packet(now - start_time, args.device_id)
            payload = json.dumps(packet)
            info = client.publish(args.topic, payload, qos=0)
            info.wait_for_publish(timeout=5.0)
            sent_count += 1
            print(f"[SENT #{sent_count}] {payload}", flush=True)

            next_tick += args.interval
            sleep_sec = next_tick - time.monotonic()
            while sleep_sec > 0 and running["active"]:
                time.sleep(min(sleep_sec, 0.25))
                sleep_sec = next_tick - time.monotonic()
    finally:
        client.loop_stop()
        client.disconnect()
        print(f"[info] simulator stopped after {sent_count} packets.", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
