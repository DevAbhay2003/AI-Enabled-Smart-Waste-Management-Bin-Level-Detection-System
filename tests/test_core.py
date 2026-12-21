"""Unit and API tests for ultrasonic math, analytics, storage, simulator, and FastAPI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.analytics import estimate_time_to_full, optimize_collection_route
from src.api import create_app
from src.models import (
    TelemetryReading,
    classify_fill_status,
    distance_to_fill_level,
    fill_level_to_distance,
)
from src.simulator import SmartBinSimulator
from src.storage import WasteStorage


def test_ultrasonic_calibration_math() -> None:
    assert distance_to_fill_level(30.0, 30.0) == 0.0
    assert distance_to_fill_level(15.0, 30.0) == 50.0
    assert distance_to_fill_level(5.0, 30.0) == 83.3
    assert distance_to_fill_level(35.0, 30.0) == 0.0
    assert distance_to_fill_level(-1.0, 30.0) == 100.0
    assert fill_level_to_distance(50.0, 30.0) == 15.0


def test_status_classification_thresholds() -> None:
    assert classify_fill_status(25.0) == "normal"
    assert classify_fill_status(50.0) == "warning"
    assert classify_fill_status(80.0) == "warning"
    assert classify_fill_status(80.1) == "critical"


def test_time_to_full_ignores_prior_collection_drop() -> None:
    t0 = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)
    readings = [
        TelemetryReading("BIN-01", (t0 + timedelta(hours=0)).isoformat(), 3.0, 90.0, 28, 55, 250, 95),
        # Emptied at hour 1 -> should start regression from here
        TelemetryReading("BIN-01", (t0 + timedelta(hours=1)).isoformat(), 27.0, 10.0, 28, 55, 180, 95),
        TelemetryReading("BIN-01", (t0 + timedelta(hours=2)).isoformat(), 21.0, 30.0, 28, 55, 200, 95),
        TelemetryReading("BIN-01", (t0 + timedelta(hours=3)).isoformat(), 15.0, 50.0, 28, 55, 220, 95),
    ]
    forecast = estimate_time_to_full(readings, target_level_pct=90.0)
    assert abs(forecast.fill_rate_pct_per_hour - 20.0) < 0.2
    assert forecast.hours_to_full is not None
    assert abs(forecast.hours_to_full - 2.0) < 0.1


def test_storage_simulator_and_route_optimization(tmp_path) -> None:
    db_file = tmp_path / "test_waste.db"
    store = WasteStorage(db_path=db_file)
    sim = SmartBinSimulator(store, seed=123)

    bins = store.get_bins()
    assert len(bins) == 8

    # Initial seed has critical bins (>80%) with unacknowledged alerts
    alerts = store.get_alerts(include_acknowledged=False)
    assert len(alerts) >= 2

    # Simulator tick produces 8 readings and MQTT packets
    emitted = sim.step()
    assert len(emitted) == 8
    packets = sim.recent_packets(limit=20)
    assert any(p.topic.endswith("/data") for p in packets)

    # Route optimizer produces fewer stops than all 8 bins and saves distance
    latest = store.get_latest_readings()
    recent = store.get_all_recent_readings()
    forecasts = {bid: estimate_time_to_full(rs) for bid, rs in recent.items()}
    plan = optimize_collection_route(bins, latest, forecasts, min_fill_pct=80.0, max_hours_to_full=1.0)
    assert 1 <= len(plan.stops) < len(bins)
    assert plan.total_distance_km < plan.baseline_distance_km
    assert plan.distance_saved_pct > 0
    assert "google.com/maps/dir" in plan.google_maps_url

    # Collecting a critical bin drops level below 10% and resolves its alerts
    reset = store.mark_bin_collected("BIN-01", actor="test_crew")
    assert reset.fill_level_pct < 10.0
    remaining_bin01_alerts = [a for a in store.get_alerts(include_acknowledged=False) if a.bin_id == "BIN-01"]
    assert remaining_bin01_alerts == []


def test_rest_api_endpoints(tmp_path) -> None:
    store = WasteStorage(db_path=tmp_path / "api_waste.db")
    app = create_app(storage=store)
    client = app.test_client()

    health = client.get("/health")
    assert health.status_code == 200
    assert health.get_json()["bins_registered"] == 8

    bins_resp = client.get("/api/v1/bins")
    assert bins_resp.status_code == 200
    assert len(bins_resp.get_json()) == 8

    post_resp = client.post(
        "/api/v1/telemetry",
        json={
            "bin_id": "BIN-04",
            "distance_cm": 3.5,
            "temp": 31.0,
            "hum": 64.0,
            "gas_ppm": 490.0,
            "battery_pct": 88.0,
        },
    )
    assert post_resp.status_code == 200
    body = post_resp.get_json()
    assert body["reading"]["fill_level_pct"] > 80.0
    assert len(body["alerts_triggered"]) >= 1

    route_resp = client.get("/api/v1/routes/optimize")
    assert route_resp.status_code == 200
    assert route_resp.get_json()["total_distance_km"] > 0
