#!/usr/bin/env python3
"""
Time-to-Full Predictor
Uses Ordinary Least Squares (OLS) linear regression on fill-level time series
to estimate when each bin will hit 80% (alert) and 100% (overflow).

Supports:
  --sample        Built-in sample dataset (no external files needed)
  --csv FILE      CSV with columns: bin_id,ts,level (ts = unix seconds)
  --mqtt          Listen to live MQTT telemetry for --duration seconds
"""

import argparse
import csv
import json
import time
from collections import defaultdict
import paho.mqtt.client as mqtt


def linear_regression(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Return (slope, intercept) for y = slope * x + intercept."""
    n = len(xs)
    if n < 2:
        return 0.0, ys[-1] if ys else 0.0
    sum_x = sum(xs)
    sum_y = sum(ys)
    sum_xy = sum(x * y for x, y in zip(xs, ys))
    sum_xx = sum(x * x for x in xs)
    denom = n * sum_xx - sum_x * sum_x
    if abs(denom) < 1e-9:
        return 0.0, sum_y / n
    slope = (n * sum_xy - sum_x * sum_y) / denom
    intercept = (sum_y - slope * sum_x) / n
    return slope, intercept


def predict_bin(bin_id: str, points: list[tuple[float, float]], target_pct: float = 100.0) -> dict:
    points = sorted(points, key=lambda p: p[0])
    t0 = points[0][0]
    hours = [(t - t0) / 3600.0 for t, _ in points]
    levels = [lvl for _, lvl in points]

    slope_per_hr, _ = linear_regression(hours, levels)
    current_level = levels[-1]

    if current_level >= target_pct:
        eta_hours = 0.0
    elif slope_per_hr <= 0.05:
        eta_hours = None
    else:
        eta_hours = round((target_pct - current_level) / slope_per_hr, 2)

    return {
        "bin_id": bin_id,
        "current_level": round(current_level, 1),
        "fill_rate_pct_per_hr": round(slope_per_hr, 2),
        "eta_hours_to_target": eta_hours,
        "target_pct": target_pct,
    }


def generate_sample_data() -> dict[str, list[tuple[float, float]]]:
    now = time.time()
    return {
        "BIN-01": [(now - (5 - i) * 1800, 35.0 + i * 9.2) for i in range(6)],
        "BIN-02": [(now - (5 - i) * 1800, 20.0 + i * 4.5) for i in range(6)],
        "BIN-03": [(now - (5 - i) * 1800, 62.0 + i * 6.8) for i in range(6)],
        "BIN-04": [(now - (5 - i) * 1800, 15.0 + i * 1.2) for i in range(6)],
    }


def load_csv(path: str) -> dict[str, list[tuple[float, float]]]:
    series: dict[str, list[tuple[float, float]]] = defaultdict(list)
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            series[row["bin_id"]].append((float(row["ts"]), float(row["level"])))
    return series


def collect_mqtt(broker: str, port: int, duration: int) -> dict[str, list[tuple[float, float]]]:
    series: dict[str, list[tuple[float, float]]] = defaultdict(list)

    def on_message(client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            series[data["bin_id"]].append((time.time(), float(data["level"])))
        except (KeyError, ValueError, json.JSONDecodeError):
            pass

    client = mqtt.Client(client_id="smartbin-time-to-full")
    client.on_message = on_message
    client.connect(broker, port, keepalive=60)
    client.subscribe("smartbin/+/data")
    client.loop_start()
    print(f"[MQTT] Collecting telemetry for {duration}s from {broker}:{port}...")
    time.sleep(duration)
    client.loop_stop()
    client.disconnect()
    return series


def main() -> None:
    parser = argparse.ArgumentParser(description="Predict time-to-full via linear regression")
    parser.add_argument("--sample", action="store_true", help="Use built-in sample dataset")
    parser.add_argument("--csv", help="Path to CSV file (columns: bin_id,ts,level)")
    parser.add_argument("--mqtt", action="store_true", help="Collect live data from MQTT")
    parser.add_argument("--broker", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--duration", type=int, default=20, help="MQTT collection seconds")
    parser.add_argument("--target", type=float, default=100.0, help="Target fill % (default 100)")
    args = parser.parse_args()

    if args.csv:
        data = load_csv(args.csv)
    elif args.mqtt:
        data = collect_mqtt(args.broker, args.port, args.duration)
    else:
        data = generate_sample_data()

    print(f"\n{'BIN':<10} {'LEVEL':>8} {'RATE(%/hr)':>12} {f'ETA->{args.target:.0f}%':>14}")
    print("-" * 48)
    for bin_id in sorted(data):
        res = predict_bin(bin_id, data[bin_id], target_pct=args.target)
        eta_str = (
            "FULL" if res["eta_hours_to_target"] == 0.0
            else "N/A (flat)" if res["eta_hours_to_target"] is None
            else f"{res['eta_hours_to_target']:.2f} hrs"
        )
        print(
            f"{res['bin_id']:<10} {res['current_level']:>7.1f}% "
            f"{res['fill_rate_pct_per_hr']:>11.2f} {eta_str:>14}"
        )


if __name__ == "__main__":
    main()
