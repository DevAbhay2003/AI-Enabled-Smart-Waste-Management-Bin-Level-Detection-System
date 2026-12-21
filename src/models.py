"""Domain models, ultrasonic calibration math, and status classification."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

BinStatus = Literal["normal", "warning", "critical"]


def utc_now_iso() -> str:
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def distance_to_fill_level(distance_cm: float, bin_depth_cm: float = 30.0) -> float:
    """Convert HC-SR04 lid-to-waste distance (cm) into clamped fill percentage [0, 100]."""
    if bin_depth_cm <= 0:
        raise ValueError("bin_depth_cm must be positive")
    raw = 100.0 - (distance_cm / bin_depth_cm * 100.0)
    return round(max(0.0, min(100.0, raw)), 1)


def fill_level_to_distance(fill_level_pct: float, bin_depth_cm: float = 30.0) -> float:
    """Convert fill percentage [0, 100] back into expected HC-SR04 distance (cm)."""
    clamped = max(0.0, min(100.0, fill_level_pct))
    return round(bin_depth_cm * (1.0 - clamped / 100.0), 2)


def classify_fill_status(fill_level_pct: float) -> BinStatus:
    """Classify fill level using project thresholds: <50% normal, 50-80% warning, >80% critical."""
    if fill_level_pct > 80.0:
        return "critical"
    if fill_level_pct >= 50.0:
        return "warning"
    return "normal"


def status_color_rgb(status: BinStatus) -> list[int]:
    """Return RGBA color list for PyDeck map markers."""
    return {
        "normal": [34, 197, 94, 210],     # Green < 50%
        "warning": [245, 158, 11, 220],   # Amber 50-80%
        "critical": [239, 68, 68, 240],   # Red > 80%
    }[status]


@dataclass(slots=True)
class BinNode:
    """Physical smart bin metadata and deployment coordinates."""

    bin_id: str
    name: str
    zone: str
    latitude: float
    longitude: float
    bin_depth_cm: float = 30.0
    waste_type: str = "General"
    hardware_profile: str = "ESP32 + HC-SR04 + DHT11 + MQ-135"


@dataclass(slots=True)
class TelemetryReading:
    """Single telemetry packet published by an ESP32 node or simulator."""

    bin_id: str
    timestamp: str
    distance_cm: float
    fill_level_pct: float
    temp_c: float
    humidity_pct: float
    gas_ppm: float
    battery_pct: float
    rssi_dbm: int = -62
    source: str = "simulator"


@dataclass(slots=True)
class AlertRecord:
    """Alert generated when fill level exceeds 80% or odor/gas crosses threshold."""

    id: int
    bin_id: str
    alert_type: str
    severity: Literal["warning", "critical"]
    message: str
    fill_level_pct: float
    created_at: str
    acknowledged: bool = False
    acknowledged_at: str | None = None
    acknowledged_by: str | None = None
