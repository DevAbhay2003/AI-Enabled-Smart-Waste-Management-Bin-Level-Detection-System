"""Flask + Pydantic REST API for ESP32 HTTP telemetry ingestion, alerts, and route optimization."""

from __future__ import annotations

from dataclasses import asdict
from typing import Optional

from flask import Flask, jsonify, request
from flask_cors import CORS
from pydantic import BaseModel, Field, ValidationError

from src.analytics import estimate_time_to_full, optimize_collection_route
from src.models import TelemetryReading, classify_fill_status, distance_to_fill_level, utc_now_iso
from src.simulator import SmartBinSimulator
from src.storage import WasteStorage


class TelemetryPayload(BaseModel):
    """JSON payload matching ESP32 firmware Step 4 (supports distance_cm or level)."""

    bin_id: str = Field(..., examples=["BIN-01"])
    distance_cm: Optional[float] = Field(None, ge=0.0, le=500.0)
    level: Optional[float] = Field(None, ge=0.0, le=100.0)
    temp: float = Field(28.0, ge=-20.0, le=85.0)
    hum: float = Field(55.0, ge=0.0, le=100.0)
    gas_ppm: float = Field(210.0, ge=0.0, le=5000.0)
    battery_pct: float = Field(92.0, ge=0.0, le=100.0)
    rssi_dbm: int = Field(-62, ge=-120, le=0)
    source: str = Field("esp32_http")


class AckPayload(BaseModel):
    actor: str = Field("operator")


def create_app(storage: WasteStorage | None = None) -> Flask:
    """Create a Flask application bound to the provided or default SQLite storage."""
    store = storage or WasteStorage()
    sim = SmartBinSimulator(store)
    app = Flask(__name__)
    CORS(app)
    app.config["storage"] = store
    app.config["simulator"] = sim

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "bins_registered": len(store.get_bins())})

    @app.get("/api/v1/bins")
    def list_bins():
        bins = store.get_bins()
        latest = store.get_latest_readings()
        recent = store.get_all_recent_readings(limit_per_bin=30)
        items: list[dict] = []
        for b in bins:
            r = latest.get(b.bin_id)
            forecast = estimate_time_to_full(recent.get(b.bin_id, []))
            items.append(
                {
                    **asdict(b),
                    "latest": asdict(r) if r else None,
                    "status": classify_fill_status(r.fill_level_pct) if r else "normal",
                    "fill_rate_pct_per_hour": forecast.fill_rate_pct_per_hour,
                    "hours_to_full": forecast.hours_to_full,
                }
            )
        return jsonify(items)

    @app.get("/api/v1/bins/<bin_id>/readings")
    def bin_readings(bin_id: str):
        if not store.get_bin(bin_id):
            return jsonify({"detail": f"Bin {bin_id} not found"}), 404
        limit = request.args.get("limit", default=50, type=int)
        limit = max(1, min(500, limit))
        return jsonify([asdict(r) for r in store.get_readings_for_bin(bin_id, limit=limit)])

    @app.post("/api/v1/telemetry")
    def ingest_telemetry():
        raw = request.get_json(silent=True) or {}
        try:
            payload = TelemetryPayload.model_validate(raw)
        except ValidationError as exc:
            return jsonify({"detail": exc.errors()}), 422

        bin_node = store.get_bin(payload.bin_id)
        if not bin_node:
            return jsonify({"detail": f"Unknown bin_id: {payload.bin_id}"}), 404
        if payload.distance_cm is None and payload.level is None:
            return jsonify({"detail": "Provide either distance_cm or level"}), 422

        if payload.distance_cm is not None:
            dist = round(payload.distance_cm, 2)
            lvl = distance_to_fill_level(dist, bin_node.bin_depth_cm)
        else:
            lvl = round(float(payload.level), 1)
            dist = round(bin_node.bin_depth_cm * (1.0 - lvl / 100.0), 2)

        reading = TelemetryReading(
            bin_id=payload.bin_id,
            timestamp=utc_now_iso(),
            distance_cm=dist,
            fill_level_pct=lvl,
            temp_c=round(payload.temp, 1),
            humidity_pct=round(payload.hum, 1),
            gas_ppm=round(payload.gas_ppm, 1),
            battery_pct=round(payload.battery_pct, 1),
            rssi_dbm=payload.rssi_dbm,
            source=payload.source,
        )
        alerts = store.record_reading(reading, evaluate_alerts=True)
        return jsonify(
            {
                "accepted": True,
                "reading": asdict(reading),
                "alerts_triggered": [asdict(a) for a in alerts],
            }
        )

    @app.get("/api/v1/alerts")
    def list_alerts():
        include_ack = request.args.get("include_acknowledged", "false").lower() == "true"
        return jsonify([asdict(a) for a in store.get_alerts(include_acknowledged=include_ack)])

    @app.post("/api/v1/alerts/<int:alert_id>/ack")
    def ack_alert(alert_id: int):
        raw = request.get_json(silent=True) or {}
        body = AckPayload.model_validate(raw)
        updated = store.acknowledge_alert(alert_id, actor=body.actor)
        if not updated:
            return jsonify({"detail": "Alert not found or already acknowledged"}), 404
        return jsonify({"acknowledged": True, "alert_id": alert_id})

    @app.post("/api/v1/bins/<bin_id>/collect")
    def collect_bin(bin_id: str):
        if not store.get_bin(bin_id):
            return jsonify({"detail": f"Bin {bin_id} not found"}), 404
        raw = request.get_json(silent=True) or {}
        body = AckPayload.model_validate(raw)
        reading = store.mark_bin_collected(bin_id, actor=body.actor)
        return jsonify({"collected": True, "reading": asdict(reading)})

    @app.post("/api/v1/simulator/step")
    def run_simulator_step():
        emitted = sim.step()
        return jsonify({"emitted_count": len(emitted), "readings": [asdict(r) for r in emitted]})

    @app.get("/api/v1/routes/optimize")
    def get_optimized_route():
        min_fill_pct = request.args.get("min_fill_pct", default=80.0, type=float)
        max_hours_to_full = request.args.get("max_hours_to_full", default=3.0, type=float)
        bins = store.get_bins()
        latest = store.get_latest_readings()
        recent = store.get_all_recent_readings(limit_per_bin=30)
        forecasts = {bid: estimate_time_to_full(rs) for bid, rs in recent.items()}
        plan = optimize_collection_route(
            bins=bins,
            latest_by_bin=latest,
            forecasts_by_bin=forecasts,
            min_fill_pct=min_fill_pct,
            max_hours_to_full=max_hours_to_full,
        )
        return jsonify(asdict(plan))

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
