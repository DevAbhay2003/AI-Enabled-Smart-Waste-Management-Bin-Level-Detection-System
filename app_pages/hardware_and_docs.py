"""Hardware wiring, live MQTT topic inspector, ThingSpeak & Node-RED integration docs."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from src.dashboard_helpers import get_simulator, get_storage

storage = get_storage()
simulator = get_simulator()

st.title("ESP32 firmware, wiring & MQTT broker monitor", icon=":material/memory:")
st.caption("Inspect live MQTT packets (`smartbin/{id}/data` & `smartbin/{id}/alert`), pin connections, and cloud integration.")

col_pins, col_mqtt = st.columns(2)

with col_pins:
    with st.container(border=True):
        st.subheader("ESP32 wiring specification (Step 3)", icon=":material/cable:")
        wiring_df = pd.DataFrame(
            [
                {"Component": "HC-SR04 Ultrasonic", "Pin": "VCC", "ESP32 GPIO": "5V / VIN", "Notes": "5 V regulated power"},
                {"Component": "HC-SR04 Ultrasonic", "Pin": "GND", "ESP32 GPIO": "GND", "Notes": "Common ground"},
                {"Component": "HC-SR04 Ultrasonic", "Pin": "TRIG", "ESP32 GPIO": "GPIO 5", "Notes": "10 us trigger pulse"},
                {"Component": "HC-SR04 Ultrasonic", "Pin": "ECHO", "ESP32 GPIO": "GPIO 18", "Notes": "Use 5V->3.3V divider (1k / 2k)"},
                {"Component": "MQ-135 Gas Sensor", "Pin": "AO", "ESP32 GPIO": "GPIO 34", "Notes": "ADC1 analog odor reading"},
                {"Component": "DHT11 Temp/Humidity", "Pin": "DATA", "ESP32 GPIO": "GPIO 4", "Notes": "Decomposition monitoring"},
                {"Component": "Local Alert LED / Relay", "Pin": "IN", "ESP32 GPIO": "GPIO 2 / 15", "Notes": "Triggers when fill > 80%"},
            ]
        )
        st.table(wiring_df, alt="ESP32 hardware pinout mapping for HC-SR04, MQ-135, DHT11, and local alert indicator")

with col_mqtt:
    with st.container(border=True):
        st.subheader("Live MQTT topic stream", icon=":material/wifi_tethering:")
        packets = simulator.recent_packets(limit=12)
        if not packets:
            st.info("Click 'Simulate ESP32 tick' in the sidebar to inspect live MQTT messages.")
        else:
            pkt_df = pd.DataFrame(
                [
                    {"Timestamp": p.timestamp, "Topic": p.topic, "Payload": p.payload}
                    for p in packets
                ]
            )
            st.dataframe(
                pkt_df,
                hide_index=True,
                alt="Recent MQTT packets published to smartbin data and alert topics",
            )

col_cloud, col_fw = st.columns(2)

with col_cloud:
    with st.container(border=True):
        st.subheader("Cloud API & Node-RED / ThingSpeak payloads", icon=":material/cloud_upload:")
        latest = storage.get_latest_readings()
        sample = latest.get("BIN-01") or next(iter(latest.values()), None)
        if sample:
            thingspeak_payload = {
                "api_key": "YOUR_THINGSPEAK_WRITE_KEY",
                "field1": sample.fill_level_pct,
                "field2": sample.temp_c,
                "field3": sample.humidity_pct,
                "field4": sample.gas_ppm,
            }
            st.markdown("**REST HTTP endpoint (from ESP32):** `POST http://<host>:8000/api/v1/telemetry`")
            st.code(
                json.dumps(
                    {
                        "bin_id": sample.bin_id,
                        "distance_cm": sample.distance_cm,
                        "level": sample.fill_level_pct,
                        "temp": sample.temp_c,
                        "hum": sample.humidity_pct,
                        "gas_ppm": sample.gas_ppm,
                    },
                    indent=2,
                ),
                language="json",
            )
            st.markdown("**ThingSpeak HTTP POST payload (Step 6):**")
            st.code(json.dumps(thingspeak_payload, indent=2), language="json")

        st.markdown("**Node-RED email alert function (Step 7):**")
        st.code(
            'if (msg.payload.level > 80) {\n'
            '  return { payload: "Bin " + msg.payload.bin_id + " is almost full! Please schedule pickup." };\n'
            '}\nreturn null;',
            language="javascript",
        )

with col_fw:
    with st.container(border=True):
        st.subheader("ESP32 Arduino firmware (Step 4 & Step 8)", icon=":material/code:")
        fw_path = Path(__file__).resolve().parent.parent / "firmware" / "esp32_smart_bin.ino"
        if fw_path.exists():
            fw_code = fw_path.read_text(encoding="utf-8")
            st.download_button(
                "Download esp32_smart_bin.ino",
                data=fw_code.encode("utf-8"),
                file_name="esp32_smart_bin.ino",
                mime="text/plain",
                icon=":material/download:",
            )
            st.code(fw_code, language="cpp", height=420)
        else:
            st.error("Firmware file firmware/esp32_smart_bin.ino not found.")
