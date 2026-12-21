"""IoT bin telemetry simulator and MQTT-style topic bus (with optional paho-mqtt bridge)."""

from __future__ import annotations

import json
import random
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

from src.models import (
    TelemetryReading,
    distance_to_fill_level,
    fill_level_to_distance,
    utc_now_iso,
)
from src.storage import WasteStorage

try:
    import paho.mqtt.client as paho_mqtt  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional external dependency
    paho_mqtt = None


@dataclass(slots=True)
class MqttPacket:
    """Recorded MQTT message on smartbin/{id}/data or smartbin/{id}/alert."""

    timestamp: str
    topic: str
    payload: str
    qos: int = 0


class SmartBinSimulator:
    """Generates realistic ESP32 ultrasonic, DHT11, and MQ-135 telemetry across all bins."""

    def __init__(
        self,
        storage: WasteStorage,
        *,
        seed: int | None = None,
        mqtt_broker: str | None = None,
        mqtt_port: int = 1883,
    ) -> None:
        self.storage = storage
        self._rng = random.Random(seed)
        self._lock = threading.RLock()
        self.mqtt_log: deque[MqttPacket] = deque(maxlen=150)
        self._external_mqtt_client: Any = None

        if mqtt_broker and paho_mqtt is not None:
            try:
                client = paho_mqtt.Client()
                client.connect(mqtt_broker, mqtt_port, keepalive=30)
                client.loop_start()
                self._external_mqtt_client = client
            except Exception:
                self._external_mqtt_client = None

    def step(
        self,
        *,
        bin_ids: list[str] | None = None,
        fill_increment_range: tuple[float, float] = (1.5, 5.5),
        auto_collect_overflow: bool = False,
    ) -> list[TelemetryReading]:
        """Advance simulation by one telemetry tick for all or selected bins."""
        with self._lock:
            bins = self.storage.get_bins()
            if bin_ids is not None:
                wanted = set(bin_ids)
                bins = [b for b in bins if b.bin_id in wanted]

            latest_map = self.storage.get_latest_readings()
            emitted: list[TelemetryReading] = []

            for b in bins:
                prev = latest_map.get(b.bin_id)
                prev_level = prev.fill_level_pct if prev else self._rng.uniform(10.0, 40.0)

                if auto_collect_overflow and prev_level >= 95.0:
                    collected = self.storage.mark_bin_collected(b.bin_id, actor="auto_dispatch")
                    self._publish_mqtt(b.bin_id, collected, is_alert=False)
                    emitted.append(collected)
                    continue

                # Food court & gate bins fill slightly faster than quieter zones.
                zone_factor = 1.35 if b.waste_type == "Organic" else 1.0
                delta = self._rng.uniform(*fill_increment_range) * zone_factor
                new_level = round(min(100.0, prev_level + delta), 1)

                # Simulate HC-SR04 measurement jitter within +/-0.4 cm (< +/-2 cm spec).
                ideal_dist = fill_level_to_distance(new_level, b.bin_depth_cm)
                noisy_dist = round(
                    max(0.5, min(b.bin_depth_cm, ideal_dist + self._rng.uniform(-0.35, 0.35))),
                    2,
                )
                measured_level = distance_to_fill_level(noisy_dist, b.bin_depth_cm)

                prev_temp = prev.temp_c if prev else 28.0
                prev_hum = prev.humidity_pct if prev else 55.0
                prev_gas = prev.gas_ppm if prev else 220.0
                prev_batt = prev.battery_pct if prev else 92.0

                temp_c = round(max(18.0, min(45.0, prev_temp + self._rng.uniform(-0.3, 0.4))), 1)
                humidity_pct = round(max(30.0, min(92.0, prev_hum + self._rng.uniform(-0.8, 1.0))), 1)
                # Gas tends to climb slightly with fill level and organic waste.
                gas_drift = 6.0 if (b.waste_type == "Organic" and measured_level > 65.0) else 2.0
                gas_ppm = round(
                    max(140.0, min(750.0, prev_gas + self._rng.uniform(-5.0, 8.0) + gas_drift)),
                    1,
                )
                battery_pct = round(max(15.0, prev_batt - self._rng.uniform(0.02, 0.08)), 1)

                reading = TelemetryReading(
                    bin_id=b.bin_id,
                    timestamp=utc_now_iso(),
                    distance_cm=noisy_dist,
                    fill_level_pct=measured_level,
                    temp_c=temp_c,
                    humidity_pct=humidity_pct,
                    gas_ppm=gas_ppm,
                    battery_pct=battery_pct,
                    rssi_dbm=self._rng.randint(-74, -52),
                    source="simulator",
                )
                alerts = self.storage.record_reading(reading, evaluate_alerts=True)
                self._publish_mqtt(b.bin_id, reading, is_alert=bool(alerts or measured_level > 80.0))
                emitted.append(reading)

            return emitted

    def inject_custom_reading(
        self,
        bin_id: str,
        distance_cm: float,
        temp_c: float = 29.0,
        humidity_pct: float = 58.0,
        gas_ppm: float = 240.0,
        battery_pct: float = 90.0,
        source: str = "manual_calibration",
    ) -> TelemetryReading:
        """Inject a synthetic or calibration reading for a single bin."""
        bin_node = self.storage.get_bin(bin_id)
        if not bin_node:
            raise ValueError(f"Unknown bin_id: {bin_id}")

        level_pct = distance_to_fill_level(distance_cm, bin_node.bin_depth_cm)
        reading = TelemetryReading(
            bin_id=bin_id,
            timestamp=utc_now_iso(),
            distance_cm=round(distance_cm, 2),
            fill_level_pct=level_pct,
            temp_c=round(temp_c, 1),
            humidity_pct=round(humidity_pct, 1),
            gas_ppm=round(gas_ppm, 1),
            battery_pct=round(battery_pct, 1),
            rssi_dbm=-59,
            source=source,
        )
        alerts = self.storage.record_reading(reading, evaluate_alerts=True)
        self._publish_mqtt(bin_id, reading, is_alert=bool(alerts or level_pct > 80.0))
        return reading

    def _publish_mqtt(self, bin_id: str, reading: TelemetryReading, *, is_alert: bool) -> None:
        data_topic = f"smartbin/{bin_id}/data"
        payload_dict = {
            "bin_id": reading.bin_id,
            "distance_cm": reading.distance_cm,
            "level": reading.fill_level_pct,
            "temp": reading.temp_c,
            "hum": reading.humidity_pct,
            "gas_ppm": reading.gas_ppm,
            "battery_pct": reading.battery_pct,
            "ts": reading.timestamp,
        }
        payload_json = json.dumps(payload_dict)
        self.mqtt_log.appendleft(MqttPacket(timestamp=reading.timestamp, topic=data_topic, payload=payload_json))

        if self._external_mqtt_client is not None:
            self._external_mqtt_client.publish(data_topic, payload_json)

        if is_alert:
            alert_topic = f"smartbin/{bin_id}/alert"
            alert_payload = "Bin Full!" if reading.fill_level_pct > 80.0 else "Odor Threshold Exceeded!"
            self.mqtt_log.appendleft(
                MqttPacket(timestamp=reading.timestamp, topic=alert_topic, payload=alert_payload)
            )
            if self._external_mqtt_client is not None:
                self._external_mqtt_client.publish(alert_topic, alert_payload)

    def recent_packets(self, limit: int = 30) -> list[MqttPacket]:
        with self._lock:
            return list(self.mqtt_log)[:limit]
