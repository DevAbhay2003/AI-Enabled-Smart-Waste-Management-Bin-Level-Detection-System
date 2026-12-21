"""Predictive analytics (fill-rate & time-to-full) and collection route optimization."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from src.models import BinNode, TelemetryReading, classify_fill_status


@dataclass(slots=True)
class BinForecast:
    """Fill-rate analytics and predicted time-to-full for a single bin."""

    bin_id: str
    current_level_pct: float
    fill_rate_pct_per_hour: float
    hours_to_full: float | None
    status: str


@dataclass(slots=True)
class RoutePlan:
    """Optimized waste collection route across priority bins."""

    depot_lat: float
    depot_lon: float
    stops: list[dict]
    total_distance_km: float
    baseline_distance_km: float
    distance_saved_pct: float
    estimated_minutes: float
    google_maps_url: str


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 points."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _parse_ts(ts: str) -> float:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def estimate_time_to_full(
    readings: Sequence[TelemetryReading],
    target_level_pct: float = 85.0,
) -> BinForecast:
    """Estimate fill rate (%/hour) and hours until target threshold using recent readings.

    Uses readings since the most recent collection drop (where fill level dropped by >= 25%)
    so past emptying cycles do not skew the upward fill-rate slope.
    """
    if not readings:
        return BinForecast(
            bin_id="",
            current_level_pct=0.0,
            fill_rate_pct_per_hour=0.0,
            hours_to_full=None,
            status="normal",
        )

    ordered = sorted(readings, key=lambda r: r.timestamp)
    # Trim to readings after the latest collection reset.
    start_idx = 0
    for idx in range(1, len(ordered)):
        if ordered[idx - 1].fill_level_pct - ordered[idx].fill_level_pct >= 25.0:
            start_idx = idx
    window = ordered[start_idx:]

    latest = window[-1]
    status = classify_fill_status(latest.fill_level_pct)
    if latest.fill_level_pct >= target_level_pct:
        return BinForecast(
            bin_id=latest.bin_id,
            current_level_pct=latest.fill_level_pct,
            fill_rate_pct_per_hour=0.0,
            hours_to_full=0.0,
            status=status,
        )

    if len(window) < 2:
        return BinForecast(
            bin_id=latest.bin_id,
            current_level_pct=latest.fill_level_pct,
            fill_rate_pct_per_hour=0.0,
            hours_to_full=None,
            status=status,
        )

    t0 = _parse_ts(window[0].timestamp)
    xs = [(_parse_ts(r.timestamp) - t0) / 3600.0 for r in window]
    ys = [r.fill_level_pct for r in window]

    span_hours = xs[-1] - xs[0]
    if span_hours <= 1e-4:
        return BinForecast(
            bin_id=latest.bin_id,
            current_level_pct=latest.fill_level_pct,
            fill_rate_pct_per_hour=0.0,
            hours_to_full=None,
            status=status,
        )

    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom if denom > 0 else 0.0
    slope = max(0.0, round(slope, 2))

    hours_to_full = round((target_level_pct - latest.fill_level_pct) / slope, 2) if slope > 0.05 else None
    return BinForecast(
        bin_id=latest.bin_id,
        current_level_pct=latest.fill_level_pct,
        fill_rate_pct_per_hour=slope,
        hours_to_full=hours_to_full,
        status=status,
    )


def _tour_distance(depot: tuple[float, float], ordered_bins: list[BinNode]) -> float:
    if not ordered_bins:
        return 0.0
    dist = haversine_km(depot[0], depot[1], ordered_bins[0].latitude, ordered_bins[0].longitude)
    for i in range(len(ordered_bins) - 1):
        dist += haversine_km(
            ordered_bins[i].latitude,
            ordered_bins[i].longitude,
            ordered_bins[i + 1].latitude,
            ordered_bins[i + 1].longitude,
        )
    dist += haversine_km(ordered_bins[-1].latitude, ordered_bins[-1].longitude, depot[0], depot[1])
    return dist


def optimize_collection_route(
    bins: Sequence[BinNode],
    latest_by_bin: dict[str, TelemetryReading],
    forecasts_by_bin: dict[str, BinForecast] | None = None,
    min_fill_pct: float = 80.0,
    max_hours_to_full: float | None = 3.0,
    depot_lat: float = 12.9716,
    depot_lon: float = 77.5946,
) -> RoutePlan:
    """Build an optimized nearest-neighbor + 2-opt route for bins needing pickup."""
    selected: list[BinNode] = []
    for b in bins:
        reading = latest_by_bin.get(b.bin_id)
        if not reading:
            continue
        forecast = forecasts_by_bin.get(b.bin_id) if forecasts_by_bin else None
        due_by_level = reading.fill_level_pct >= min_fill_pct
        due_by_forecast = (
            max_hours_to_full is not None
            and forecast is not None
            and forecast.hours_to_full is not None
            and forecast.hours_to_full <= max_hours_to_full
        )
        if due_by_level or due_by_forecast:
            selected.append(b)

    # Baseline distance: naive tour visiting all bins in registered order.
    all_bins = list(bins)
    depot = (depot_lat, depot_lon)
    baseline_km = _tour_distance(depot, all_bins)

    if not selected:
        return RoutePlan(
            depot_lat=depot_lat,
            depot_lon=depot_lon,
            stops=[],
            total_distance_km=0.0,
            baseline_distance_km=round(baseline_km, 2),
            distance_saved_pct=100.0 if baseline_km > 0 else 0.0,
            estimated_minutes=0.0,
            google_maps_url="",
        )

    # Nearest-neighbor construction from depot.
    remaining = selected.copy()
    route: list[BinNode] = []
    cur_lat, cur_lon = depot_lat, depot_lon
    while remaining:
        nxt = min(remaining, key=lambda b: haversine_km(cur_lat, cur_lon, b.latitude, b.longitude))
        route.append(nxt)
        remaining.remove(nxt)
        cur_lat, cur_lon = nxt.latitude, nxt.longitude

    # 2-opt local search refinement.
    improved = True
    while improved and len(route) >= 3:
        improved = False
        best_dist = _tour_distance(depot, route)
        for i in range(len(route) - 1):
            for j in range(i + 2, len(route)):
                candidate = route[:i] + list(reversed(route[i : j + 1])) + route[j + 1 :]
                cand_dist = _tour_distance(depot, candidate)
                if cand_dist + 1e-6 < best_dist:
                    route = candidate
                    best_dist = cand_dist
                    improved = True

    total_km = round(_tour_distance(depot, route), 2)
    saved_pct = round(max(0.0, (baseline_km - total_km) / baseline_km * 100.0), 1) if baseline_km > 0 else 0.0
    # Assume 22 km/h urban truck speed + 4 minutes pickup dwell per stop.
    est_minutes = round((total_km / 22.0) * 60.0 + len(route) * 4.0, 1)

    stops: list[dict] = []
    prev_lat, prev_lon = depot_lat, depot_lon
    for order, b in enumerate(route, start=1):
        leg_km = round(haversine_km(prev_lat, prev_lon, b.latitude, b.longitude), 2)
        reading = latest_by_bin[b.bin_id]
        forecast = forecasts_by_bin.get(b.bin_id) if forecasts_by_bin else None
        stops.append(
            {
                "stop_order": order,
                "bin_id": b.bin_id,
                "name": b.name,
                "zone": b.zone,
                "latitude": b.latitude,
                "longitude": b.longitude,
                "fill_level_pct": reading.fill_level_pct,
                "hours_to_full": forecast.hours_to_full if forecast else None,
                "leg_distance_km": leg_km,
            }
        )
        prev_lat, prev_lon = b.latitude, b.longitude

    waypoints = "|".join(f"{s['latitude']},{s['longitude']}" for s in stops)
    gmaps_url = (
        f"https://www.google.com/maps/dir/?api=1"
        f"&origin={depot_lat},{depot_lon}"
        f"&destination={depot_lat},{depot_lon}"
        f"&waypoints={waypoints}&travelmode=driving"
    )

    return RoutePlan(
        depot_lat=depot_lat,
        depot_lon=depot_lon,
        stops=stops,
        total_distance_km=total_km,
        baseline_distance_km=round(baseline_km, 2),
        distance_saved_pct=saved_pct,
        estimated_minutes=est_minutes,
        google_maps_url=gmaps_url,
    )
