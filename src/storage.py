"""Thread-safe SQLite storage layer for smart bins, telemetry readings, and alerts."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from src.models import (
    AlertRecord,
    BinNode,
    TelemetryReading,
    distance_to_fill_level,
    fill_level_to_distance,
    utc_now_iso,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "smart_waste.db"

DEFAULT_BINS: list[BinNode] = [
    BinNode("BIN-01", "Main Gate Plaza", "North Campus", 12.9762, 77.5929, 30.0, "General"),
    BinNode("BIN-02", "Food Court Central", "Central Hub", 12.9741, 77.5964, 30.0, "Organic"),
    BinNode("BIN-03", "Engineering Block A", "Academic Wing", 12.9718, 77.5991, 30.0, "Recyclable"),
    BinNode("BIN-04", "Central Library Steps", "Central Hub", 12.9702, 77.5938, 30.0, "General"),
    BinNode("BIN-05", "Hostel Courtyard", "Residential Zone", 12.9679, 77.5978, 30.0, "Organic"),
    BinNode("BIN-06", "Transit Bus Bay", "South Gate", 12.9658, 77.5921, 30.0, "General"),
    BinNode("BIN-07", "Sports Complex", "East Wing", 12.9735, 77.6024, 30.0, "Recyclable"),
    BinNode("BIN-08", "Tech Park Atrium", "Corporate Annex", 12.9776, 77.5982, 30.0, "General"),
]

# Initial fill profile (start_pct -> current_pct) so the app opens with Normal, Warning, and Critical bins.
_SEED_PROFILES: dict[str, tuple[float, float, float, float, float]] = {
    # bin_id: (start_pct, end_pct, base_temp, base_hum, base_gas)
    "BIN-01": (48.0, 86.5, 29.5, 58.0, 320.0),
    "BIN-02": (55.0, 91.0, 31.8, 68.0, 485.0),
    "BIN-03": (35.0, 67.0, 27.4, 52.0, 210.0),
    "BIN-04": (22.0, 44.0, 26.8, 49.0, 185.0),
    "BIN-05": (44.0, 78.5, 30.6, 65.0, 390.0),
    "BIN-06": (58.0, 83.0, 29.9, 57.0, 310.0),
    "BIN-07": (12.0, 29.0, 28.0, 50.0, 175.0),
    "BIN-08": (30.0, 58.0, 27.2, 47.0, 205.0),
}


class WasteStorage:
    """Thread-safe SQLite repository for bin metadata, telemetry, and alerts."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()
        self._seed_if_empty()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bins (
                    bin_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    zone TEXT NOT NULL,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    bin_depth_cm REAL NOT NULL DEFAULT 30.0,
                    waste_type TEXT NOT NULL DEFAULT 'General',
                    hardware_profile TEXT NOT NULL DEFAULT 'ESP32 + HC-SR04 + DHT11 + MQ-135'
                );

                CREATE TABLE IF NOT EXISTS readings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bin_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    distance_cm REAL NOT NULL,
                    fill_level_pct REAL NOT NULL,
                    temp_c REAL NOT NULL,
                    humidity_pct REAL NOT NULL,
                    gas_ppm REAL NOT NULL,
                    battery_pct REAL NOT NULL,
                    rssi_dbm INTEGER NOT NULL DEFAULT -62,
                    source TEXT NOT NULL DEFAULT 'simulator',
                    FOREIGN KEY (bin_id) REFERENCES bins (bin_id)
                );

                CREATE INDEX IF NOT EXISTS idx_readings_bin_ts
                    ON readings (bin_id, timestamp DESC);

                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bin_id TEXT NOT NULL,
                    alert_type TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    message TEXT NOT NULL,
                    fill_level_pct REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    acknowledged_at TEXT,
                    acknowledged_by TEXT,
                    FOREIGN KEY (bin_id) REFERENCES bins (bin_id)
                );

                CREATE INDEX IF NOT EXISTS idx_alerts_active
                    ON alerts (acknowledged, created_at DESC);
                """
            )

    def _seed_if_empty(self) -> None:
        with self._lock, self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM bins").fetchone()[0]
            if count > 0:
                return

            self.upsert_bins(DEFAULT_BINS)
            now = datetime.now(timezone.utc).replace(microsecond=0)
            steps = 12
            for b in DEFAULT_BINS:
                start_pct, end_pct, base_t, base_h, base_g = _SEED_PROFILES[b.bin_id]
                for step in range(steps):
                    frac = step / (steps - 1)
                    ts = (now - timedelta(minutes=(steps - 1 - step) * 20)).isoformat()
                    level = round(start_pct + (end_pct - start_pct) * frac, 1)
                    dist = fill_level_to_distance(level, b.bin_depth_cm)
                    reading = TelemetryReading(
                        bin_id=b.bin_id,
                        timestamp=ts,
                        distance_cm=dist,
                        fill_level_pct=level,
                        temp_c=round(base_t + frac * 0.8, 1),
                        humidity_pct=round(base_h + frac * 2.5, 1),
                        gas_ppm=round(base_g + frac * 35.0, 1),
                        battery_pct=round(94.0 - step * 0.3, 1),
                        rssi_dbm=-58 - (hash(b.bin_id) % 15),
                        source="seed",
                    )
                    self.record_reading(reading, evaluate_alerts=(step == steps - 1))

    def upsert_bins(self, bins: Iterable[BinNode]) -> None:
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO bins (
                    bin_id, name, zone, latitude, longitude,
                    bin_depth_cm, waste_type, hardware_profile
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(bin_id) DO UPDATE SET
                    name = excluded.name,
                    zone = excluded.zone,
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    bin_depth_cm = excluded.bin_depth_cm,
                    waste_type = excluded.waste_type,
                    hardware_profile = excluded.hardware_profile
                """,
                [
                    (
                        b.bin_id,
                        b.name,
                        b.zone,
                        b.latitude,
                        b.longitude,
                        b.bin_depth_cm,
                        b.waste_type,
                        b.hardware_profile,
                    )
                    for b in bins
                ],
            )

    def get_bins(self) -> list[BinNode]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM bins ORDER BY bin_id").fetchall()
        return [
            BinNode(
                bin_id=r["bin_id"],
                name=r["name"],
                zone=r["zone"],
                latitude=r["latitude"],
                longitude=r["longitude"],
                bin_depth_cm=r["bin_depth_cm"],
                waste_type=r["waste_type"],
                hardware_profile=r["hardware_profile"],
            )
            for r in rows
        ]

    def get_bin(self, bin_id: str) -> BinNode | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM bins WHERE bin_id = ?", (bin_id,)).fetchone()
        if not r:
            return None
        return BinNode(
            bin_id=r["bin_id"],
            name=r["name"],
            zone=r["zone"],
            latitude=r["latitude"],
            longitude=r["longitude"],
            bin_depth_cm=r["bin_depth_cm"],
            waste_type=r["waste_type"],
            hardware_profile=r["hardware_profile"],
        )

    def record_reading(
        self,
        reading: TelemetryReading,
        *,
        evaluate_alerts: bool = True,
        fill_alert_threshold: float = 80.0,
        gas_alert_threshold: float = 450.0,
    ) -> list[AlertRecord]:
        """Persist a telemetry reading and optionally emit fill/odor alerts."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO readings (
                    bin_id, timestamp, distance_cm, fill_level_pct,
                    temp_c, humidity_pct, gas_ppm, battery_pct, rssi_dbm, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reading.bin_id,
                    reading.timestamp,
                    reading.distance_cm,
                    reading.fill_level_pct,
                    reading.temp_c,
                    reading.humidity_pct,
                    reading.gas_ppm,
                    reading.battery_pct,
                    reading.rssi_dbm,
                    reading.source,
                ),
            )

        created_alerts: list[AlertRecord] = []
        if evaluate_alerts:
            if reading.fill_level_pct > fill_alert_threshold:
                alert = self._create_alert_if_unacked(
                    bin_id=reading.bin_id,
                    alert_type="BIN_FULL",
                    severity="critical",
                    message=(
                        f"{reading.bin_id} is {reading.fill_level_pct:.1f}% full "
                        f"({reading.distance_cm:.1f} cm remaining). Schedule pickup."
                    ),
                    fill_level_pct=reading.fill_level_pct,
                    created_at=reading.timestamp,
                )
                if alert:
                    created_alerts.append(alert)

            if reading.gas_ppm > gas_alert_threshold:
                alert = self._create_alert_if_unacked(
                    bin_id=reading.bin_id,
                    alert_type="HIGH_ODOR",
                    severity="warning",
                    message=(
                        f"{reading.bin_id} elevated MQ-135 gas level ({reading.gas_ppm:.0f} ppm) "
                        f"at {reading.temp_c:.1f} °C."
                    ),
                    fill_level_pct=reading.fill_level_pct,
                    created_at=reading.timestamp,
                )
                if alert:
                    created_alerts.append(alert)
        return created_alerts

    def _create_alert_if_unacked(
        self,
        bin_id: str,
        alert_type: str,
        severity: str,
        message: str,
        fill_level_pct: float,
        created_at: str,
    ) -> AlertRecord | None:
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                """
                SELECT id FROM alerts
                WHERE bin_id = ? AND alert_type = ? AND acknowledged = 0
                """,
                (bin_id, alert_type),
            ).fetchone()
            if existing:
                return None

            cur = conn.execute(
                """
                INSERT INTO alerts (
                    bin_id, alert_type, severity, message, fill_level_pct, created_at, acknowledged
                ) VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                (bin_id, alert_type, severity, message, fill_level_pct, created_at),
            )
            alert_id = int(cur.lastrowid)
        return AlertRecord(
            id=alert_id,
            bin_id=bin_id,
            alert_type=alert_type,
            severity=severity,  # type: ignore[arg-type]
            message=message,
            fill_level_pct=fill_level_pct,
            created_at=created_at,
            acknowledged=False,
        )

    def get_latest_readings(self) -> dict[str, TelemetryReading]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*
                FROM readings r
                INNER JOIN (
                    SELECT bin_id, MAX(id) AS max_id
                    FROM readings
                    GROUP BY bin_id
                ) latest ON r.id = latest.max_id
                ORDER BY r.bin_id
                """
            ).fetchall()
        return {r["bin_id"]: self._row_to_reading(r) for r in rows}

    def get_readings_for_bin(self, bin_id: str, limit: int = 120) -> list[TelemetryReading]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM readings
                WHERE bin_id = ?
                ORDER BY timestamp DESC, id DESC
                LIMIT ?
                """,
                (bin_id, limit),
            ).fetchall()
        return [self._row_to_reading(r) for r in reversed(rows)]

    def get_all_recent_readings(self, limit_per_bin: int = 40) -> dict[str, list[TelemetryReading]]:
        result: dict[str, list[TelemetryReading]] = {}
        for b in self.get_bins():
            result[b.bin_id] = self.get_readings_for_bin(b.bin_id, limit=limit_per_bin)
        return result

    def get_alerts(self, include_acknowledged: bool = False, limit: int = 100) -> list[AlertRecord]:
        where = "" if include_acknowledged else "WHERE acknowledged = 0"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM alerts {where} ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            AlertRecord(
                id=r["id"],
                bin_id=r["bin_id"],
                alert_type=r["alert_type"],
                severity=r["severity"],
                message=r["message"],
                fill_level_pct=r["fill_level_pct"],
                created_at=r["created_at"],
                acknowledged=bool(r["acknowledged"]),
                acknowledged_at=r["acknowledged_at"],
                acknowledged_by=r["acknowledged_by"],
            )
            for r in rows
        ]

    def acknowledge_alert(self, alert_id: int, actor: str = "operator") -> bool:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE alerts
                SET acknowledged = 1, acknowledged_at = ?, acknowledged_by = ?
                WHERE id = ? AND acknowledged = 0
                """,
                (now, actor, alert_id),
            )
            return cur.rowcount > 0

    def mark_bin_collected(self, bin_id: str, actor: str = "collection_crew") -> TelemetryReading:
        """Record an emptied-bin reading (~4% residual) and auto-acknowledge its open alerts."""
        bin_node = self.get_bin(bin_id)
        if not bin_node:
            raise ValueError(f"Unknown bin_id: {bin_id}")

        latest = self.get_latest_readings().get(bin_id)
        depth = bin_node.bin_depth_cm
        distance_cm = round(depth * 0.96, 2)
        level_pct = distance_to_fill_level(distance_cm, depth)
        now = utc_now_iso()

        reading = TelemetryReading(
            bin_id=bin_id,
            timestamp=now,
            distance_cm=distance_cm,
            fill_level_pct=level_pct,
            temp_c=latest.temp_c if latest else 27.5,
            humidity_pct=latest.humidity_pct if latest else 52.0,
            gas_ppm=180.0,
            battery_pct=latest.battery_pct if latest else 92.0,
            rssi_dbm=latest.rssi_dbm if latest else -60,
            source="collection_reset",
        )
        self.record_reading(reading, evaluate_alerts=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE alerts
                SET acknowledged = 1, acknowledged_at = ?, acknowledged_by = ?
                WHERE bin_id = ? AND acknowledged = 0
                """,
                (now, actor, bin_id),
            )
        return reading

    @staticmethod
    def _row_to_reading(r: sqlite3.Row) -> TelemetryReading:
        return TelemetryReading(
            bin_id=r["bin_id"],
            timestamp=r["timestamp"],
            distance_cm=r["distance_cm"],
            fill_level_pct=r["fill_level_pct"],
            temp_c=r["temp_c"],
            humidity_pct=r["humidity_pct"],
            gas_ppm=r["gas_ppm"],
            battery_pct=r["battery_pct"],
            rssi_dbm=r["rssi_dbm"],
            source=r["source"],
        )
