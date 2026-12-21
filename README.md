# Smart Waste Management & Bin Level Detection System

An end-to-end IoT prototype implementing the 10-step Smart Waste Management architecture:
- **ESP32 Firmware** (`firmware/esp32_smart_bin.ino`, `firmware/WIRING_AND_SETUP.md`): HC-SR04 median-filtered ultrasonic sensing, DHT11 temperature/humidity, MQ-135 odor/gas sensing, local LED/buzzer alert (`> 80%`), deep-sleep power management, MQTT (`smartbin/{id}/data`, `smartbin/{id}/alert`), and optional HTTP POST ingestion.
- **REST Backend & Telemetry Simulator** (`src/api.py`, `src/simulator.py`, `src/storage.py`): SQLite persistence, multi-bin MQTT/HTTP telemetry ingestion, predictive time-to-full estimation (`src/analytics.py`), and nearest-neighbor + 2-opt collection route optimization.
- **Streamlit Live Dashboard** (`streamlit_app.py`, `app_pages/`): Multi-page dashboard with PyDeck geolocation map, fill-level analytics, Step 10 ultrasonic calibration tester, route manifest & Google Maps export, alert center, and live MQTT packet inspector.

## Quick Start

### 1. Run the Streamlit Dashboard (includes built-in IoT simulator)
```powershell
streamlit run streamlit_app.py
```

### 2. Run the REST Ingestion Server (optional, for real ESP32 HTTP POST or API clients)
```powershell
python -m src.api
```

### 3. Run Automated Tests
```powershell
pytest -v
```
