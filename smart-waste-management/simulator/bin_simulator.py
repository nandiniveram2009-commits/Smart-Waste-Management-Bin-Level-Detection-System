#!/usr/bin/env python3
"""
Smart Bin Fleet Simulator
Simulates 8+ garbage bins with GPS coordinates, realistic fill rates,
occasional collection resets, LWT online/offline status, and FULL alerts.
Publishes the exact JSON schema used by the ESP32 firmware.
"""

import argparse
import json
import random
import signal
import sys
import time
from dataclasses import dataclass
import paho.mqtt.client as mqtt


# Default campus/city coordinates (San Francisco Civic/Campus area)
DEFAULT_BINS = [
    ("BIN-01", 37.7749, -122.4194),
    ("BIN-02", 37.7768, -122.4162),
    ("BIN-03", 37.7731, -122.4225),
    ("BIN-04", 37.7782, -122.4201),
    ("BIN-05", 37.7715, -122.4150),
    ("BIN-06", 37.7755, -122.4258),
    ("BIN-07", 37.7795, -122.4138),
    ("BIN-08", 37.7702, -122.4199),
    ("BIN-09", 37.7740, -122.4120),
    ("BIN-10", 37.7775, -122.4240),
]

BIN_DEPTH_CM = 30.0
FULL_THRESHOLD = 80.0
HYSTERESIS = 5.0


@dataclass
class SimulatedBin:
    bin_id: str
    lat: float
    lon: float
    level: float
    fill_rate: float
    battery: int
    alert_active: bool = False

    def step(self) -> tuple[dict, bool]:
        """Advance fill level by one tick and return (telemetry_dict, trigger_alert)."""
        # Occasional collection pickup when bin is high
        if self.level >= 88.0 and random.random() < 0.18:
            self.level = random.uniform(0.0, 5.0)
            self.battery = min(100, self.battery + 1)
        else:
            delta = self.fill_rate * random.uniform(0.6, 1.5)
            self.level = min(100.0, self.level + delta)

        # Hysteresis alert check
        trigger_alert = False
        if not self.alert_active and self.level > FULL_THRESHOLD:
            self.alert_active = True
            trigger_alert = True
        elif self.alert_active and self.level < (FULL_THRESHOLD - HYSTERESIS):
            self.alert_active = False

        distance_cm = round(max(0.0, BIN_DEPTH_CM * (1.0 - self.level / 100.0)), 2)
        if self.level > 80.0:
            status = "FULL"
        elif self.level >= 50.0:
            status = "HALF"
        else:
            status = "EMPTY"

        payload = {
            "bin_id": self.bin_id,
            "level": round(self.level, 1),
            "distance_cm": distance_cm,
            "temp": round(random.uniform(20.0, 29.5), 1),
            "hum": round(random.uniform(42.0, 72.0), 1),
            "gas": int(200 + self.level * 2.8 + random.randint(-15, 20)),
            "status": status,
            "battery": self.battery,
            "rssi": random.randint(-78, -48),
            "lat": self.lat,
            "lon": self.lon,
            "ts": int(time.time()),
        }
        return payload, trigger_alert


def create_bins(count: int) -> list[SimulatedBin]:
    bins: list[SimulatedBin] = []
    for i in range(count):
        if i < len(DEFAULT_BINS):
            bin_id, lat, lon = DEFAULT_BINS[i]
        else:
            bin_id = f"BIN-{i + 1:02d}"
            lat = 37.7749 + random.uniform(-0.008, 0.008)
            lon = -122.4194 + random.uniform(-0.008, 0.008)

        bins.append(
            SimulatedBin(
                bin_id=bin_id,
                lat=round(lat, 6),
                lon=round(lon, 6),
                level=round(random.uniform(10.0, 72.0), 1),
                fill_rate=random.uniform(1.2, 4.5),
                battery=random.randint(72, 100),
            )
        )
    return bins


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate smart waste bins over MQTT")
    parser.add_argument("--broker", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--bins", type=int, default=8, help="Number of bins to simulate")
    parser.add_argument("--interval", type=float, default=3.0, help="Publish interval (seconds)")
    args = parser.parse_args()

    client = mqtt.Client(client_id="smartbin-simulator")
    client.connect(args.broker, args.port, keepalive=60)
    client.loop_start()

    sim_bins = create_bins(args.bins)

    # Announce all simulated bins online
    for b in sim_bins:
        client.publish(f"smartbin/{b.bin_id}/status", "online", qos=1, retain=True)

    running = True

    def handle_sig(signum, frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    print(f"[SIM] Publishing {len(sim_bins)} bins to {args.broker}:{args.port} every {args.interval}s...")
    try:
        while running:
            for b in sim_bins:
                data, trigger_alert = b.step()
                client.publish(f"smartbin/{b.bin_id}/data", json.dumps(data), qos=0)
                if trigger_alert:
                    client.publish(f"smartbin/{b.bin_id}/alert", "Bin Full!", qos=1)
                    print(f"[ALERT] {b.bin_id} reached {data['level']}% -> Published 'Bin Full!'")
            print(
                "[TICK] "
                + ", ".join(f"{b.bin_id}:{b.level:.0f}%" for b in sim_bins)
            )
            time.sleep(args.interval)
    finally:
        for b in sim_bins:
            client.publish(f"smartbin/{b.bin_id}/status", "offline", qos=1, retain=True)
        time.sleep(0.3)
        client.loop_stop()
        client.disconnect()
        print("[SIM] Shutdown complete.")


if __name__ == "__main__":
    main()
