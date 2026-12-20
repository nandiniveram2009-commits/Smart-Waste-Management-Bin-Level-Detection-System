#!/usr/bin/env python3
"""
ThingSpeak HTTP Logger
Subscribes to MQTT smartbin/+/data and posts level, temperature, and humidity
to ThingSpeak every 15 seconds (matching ThingSpeak's free-tier rate limit).
Supports --sample mode for dry-run / testing without a live broker.
"""

import argparse
import json
import random
import time
import requests
import paho.mqtt.client as mqtt

THINGSPEAK_ENDPOINT = "https://api.thingspeak.com/update"


def post_to_thingspeak(api_key: str, level: float, temp: float, hum: float, dry_run: bool = False) -> None:
    payload = {
        "api_key": api_key,
        "field1": round(level, 1),
        "field2": round(temp, 1),
        "field3": round(hum, 1),
    }
    if dry_run:
        print(f"[DRY-RUN] Would POST to ThingSpeak: {payload}")
        return

    resp = requests.post(THINGSPEAK_ENDPOINT, data=payload, timeout=10)
    print(f"[ThingSpeak] HTTP {resp.status_code} | Entry ID: {resp.text.strip()} | {payload}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Log bin telemetry to ThingSpeak every 15s")
    parser.add_argument("--api-key", default="DEMO_WRITE_KEY", help="ThingSpeak Write API Key")
    parser.add_argument("--broker", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--bin-id", default="BIN-01", help="Target bin_id to log")
    parser.add_argument("--interval", type=float, default=15.0, help="Upload interval (>=15s)")
    parser.add_argument("--sample", action="store_true", help="Generate sample telemetry (no MQTT)")
    parser.add_argument("--dry-run", action="store_true", help="Print payloads instead of HTTP POST")
    args = parser.parse_args()

    latest_data = {"level": 45.0, "temp": 24.0, "hum": 55.0}

    if not args.sample:
        def on_message(client, userdata, msg):
            try:
                data = json.loads(msg.payload.decode("utf-8"))
                if data.get("bin_id") == args.bin_id:
                    latest_data["level"] = float(data.get("level", 0.0))
                    latest_data["temp"] = float(data.get("temp", 0.0))
                    latest_data["hum"] = float(data.get("hum", 0.0))
            except (ValueError, json.JSONDecodeError):
                pass

        client = mqtt.Client(client_id="smartbin-thingspeak-logger")
        client.on_message = on_message
        client.connect(args.broker, args.port, keepalive=60)
        client.subscribe(f"smartbin/{args.bin_id}/data")
        client.loop_start()
        print(f"[MQTT] Listening for {args.bin_id} on {args.broker}:{args.port}...")

    try:
        while True:
            if args.sample:
                latest_data["level"] = min(100.0, latest_data["level"] + random.uniform(1.0, 4.0))
                latest_data["temp"] = random.uniform(22.0, 27.0)
                latest_data["hum"] = random.uniform(45.0, 65.0)

            post_to_thingspeak(
                args.api_key,
                latest_data["level"],
                latest_data["temp"],
                latest_data["hum"],
                dry_run=args.dry_run,
            )
            time.sleep(max(15.0, args.interval))
    except KeyboardInterrupt:
        print("\n[Logger] Stopped.")


if __name__ == "__main__":
    main()
