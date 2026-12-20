#!/usr/bin/env python3
"""
Collection Route Optimizer
Prioritizes bins exceeding a fill threshold (default > 80%), computes a
nearest-neighbour collection tour from the depot using Haversine distance,
writes route.json, and generates a Google Maps multi-stop directions link.
"""

import argparse
import json
import math
from dataclasses import dataclass, asdict


@dataclass
class BinLocation:
    bin_id: str
    lat: float
    lon: float
    level: float


SAMPLE_BINS = [
    BinLocation("BIN-01", 37.7749, -122.4194, 86.5),
    BinLocation("BIN-02", 37.7768, -122.4162, 42.0),
    BinLocation("BIN-03", 37.7731, -122.4225, 93.2),
    BinLocation("BIN-04", 37.7782, -122.4201, 81.4),
    BinLocation("BIN-05", 37.7715, -122.4150, 58.0),
    BinLocation("BIN-06", 37.7755, -122.4258, 97.1),
    BinLocation("BIN-07", 37.7795, -122.4138, 25.0),
    BinLocation("BIN-08", 37.7702, -122.4199, 88.9),
]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def nearest_neighbour_route(
    depot: tuple[float, float], bins: list[BinLocation]
) -> tuple[list[BinLocation], float]:
    remaining = list(bins)
    route: list[BinLocation] = []
    cur_lat, cur_lon = depot
    total_km = 0.0

    while remaining:
        nearest = min(
            remaining,
            key=lambda b: haversine_km(cur_lat, cur_lon, b.lat, b.lon),
        )
        total_km += haversine_km(cur_lat, cur_lon, nearest.lat, nearest.lon)
        route.append(nearest)
        cur_lat, cur_lon = nearest.lat, nearest.lon
        remaining.remove(nearest)

    # Return to depot
    if route:
        total_km += haversine_km(cur_lat, cur_lon, depot[0], depot[1])

    return route, round(total_km, 3)


def build_google_maps_url(depot: tuple[float, float], route: list[BinLocation]) -> str:
    origin = f"{depot[0]},{depot[1]}"
    if not route:
        return f"https://www.google.com/maps/search/?api=1&query={origin}"
    waypoints = "|".join(f"{b.lat},{b.lon}" for b in route)
    return (
        "https://www.google.com/maps/dir/?api=1"
        f"&origin={origin}&destination={origin}&waypoints={waypoints}&travelmode=driving"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Optimize waste collection route")
    parser.add_argument("--sample", action="store_true", help="Use built-in sample bins")
    parser.add_argument("--input", help="Optional JSON file containing list of bins")
    parser.add_argument("--threshold", type=float, default=80.0, help="Fill % priority threshold")
    parser.add_argument("--depot-lat", type=float, default=37.7740, help="Depot latitude")
    parser.add_argument("--depot-lon", type=float, default=-122.4180, help="Depot longitude")
    parser.add_argument("--output", default="route.json", help="Output route JSON file")
    args = parser.parse_args()

    if args.input:
        with open(args.input, encoding="utf-8") as f:
            raw = json.load(f)
        all_bins = [BinLocation(**item) for item in raw]
    else:
        all_bins = SAMPLE_BINS

    priority_bins = [b for b in all_bins if b.level > args.threshold]
    depot = (args.depot_lat, args.depot_lon)
    ordered_route, total_km = nearest_neighbour_route(depot, priority_bins)
    maps_url = build_google_maps_url(depot, ordered_route)

    result = {
        "depot": {"lat": depot[0], "lon": depot[1]},
        "threshold_pct": args.threshold,
        "total_stops": len(ordered_route),
        "total_distance_km": total_km,
        "google_maps_url": maps_url,
        "stops": [asdict(b) for b in ordered_route],
    }

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)

    print(f"Priority bins (>{args.threshold}%): {len(ordered_route)} of {len(all_bins)}")
    for idx, stop in enumerate(ordered_route, start=1):
        print(f"  {idx}. {stop.bin_id} ({stop.level:.1f}%) @ ({stop.lat}, {stop.lon})")
    print(f"Total Distance (round-trip): {total_km} km")
    print(f"Saved route to: {args.output}")
    print(f"Google Maps URL:\n  {maps_url}")


if __name__ == "__main__":
    main()
