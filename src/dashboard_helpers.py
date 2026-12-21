"""Shared Streamlit session helpers and dataframe builders."""

from __future__ import annotations

from dataclasses import asdict

import pandas as pd
import streamlit as st

from src.analytics import BinForecast, estimate_time_to_full
from src.models import classify_fill_status, status_color_rgb
from src.simulator import SmartBinSimulator
from src.storage import WasteStorage


@st.cache_resource
def get_shared_backend() -> tuple[WasteStorage, SmartBinSimulator]:
    """Initialize and cache the singleton SQLite storage and simulator."""
    storage = WasteStorage()
    simulator = SmartBinSimulator(storage, seed=42)
    return storage, simulator


def get_storage() -> WasteStorage:
    if "storage" in st.session_state:
        return st.session_state["storage"]
    storage, _ = get_shared_backend()
    return storage


def get_simulator() -> SmartBinSimulator:
    if "simulator" in st.session_state:
        return st.session_state["simulator"]
    _, simulator = get_shared_backend()
    return simulator


def build_fleet_dataframe(storage: WasteStorage) -> tuple[pd.DataFrame, dict[str, BinForecast]]:
    """Return an enriched per-bin DataFrame and forecast lookup dictionary."""
    bins = storage.get_bins()
    latest = storage.get_latest_readings()
    recent = storage.get_all_recent_readings(limit_per_bin=40)

    rows: list[dict] = []
    forecasts: dict[str, BinForecast] = {}

    for b in bins:
        r = latest.get(b.bin_id)
        forecast = estimate_time_to_full(recent.get(b.bin_id, []))
        forecasts[b.bin_id] = forecast
        fill_pct = r.fill_level_pct if r else 0.0
        status = classify_fill_status(fill_pct)
        status_label = {
            "normal": "Normal (<50%)",
            "warning": "Filling (50-80%)",
            "critical": "Critical (>80%)",
        }[status]
        rows.append(
            {
                "bin_id": b.bin_id,
                "name": b.name,
                "zone": b.zone,
                "waste_type": b.waste_type,
                "latitude": b.latitude,
                "longitude": b.longitude,
                "bin_depth_cm": b.bin_depth_cm,
                "distance_cm": r.distance_cm if r else b.bin_depth_cm,
                "fill_level_pct": fill_pct,
                "temp_c": r.temp_c if r else 0.0,
                "humidity_pct": r.humidity_pct if r else 0.0,
                "gas_ppm": r.gas_ppm if r else 0.0,
                "battery_pct": r.battery_pct if r else 0.0,
                "rssi_dbm": r.rssi_dbm if r else -70,
                "status": status,
                "status_label": status_label,
                "color_rgba": status_color_rgb(status),
                "fill_rate_pct_per_hour": forecast.fill_rate_pct_per_hour,
                "hours_to_full": forecast.hours_to_full,
                "last_updated": r.timestamp if r else "",
            }
        )

    df = pd.DataFrame(rows)
    return df, forecasts


def readings_to_dataframe(readings: list) -> pd.DataFrame:
    """Convert a list of TelemetryReading dataclasses into a time-indexed DataFrame."""
    if not readings:
        return pd.DataFrame()
    df = pd.DataFrame([asdict(r) for r in readings])
    df["timestamp_dt"] = pd.to_datetime(df["timestamp"])
    return df
