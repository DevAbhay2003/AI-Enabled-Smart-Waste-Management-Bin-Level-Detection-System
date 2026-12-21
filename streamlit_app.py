"""Main entrypoint for the Smart Waste Management & Bin Level Detection dashboard."""

from __future__ import annotations

import streamlit as st

from src.dashboard_helpers import get_shared_backend

st.set_page_config(
    page_title="Smart waste management system",
    page_icon=":material/delete_sweep:",
    layout="wide",
)

default_storage, default_simulator = get_shared_backend()
st.session_state.setdefault("storage", default_storage)
st.session_state.setdefault("simulator", default_simulator)
st.session_state.setdefault("auto_stream", False)

storage = st.session_state["storage"]
simulator = st.session_state["simulator"]

with st.sidebar:
    st.markdown("### :material/sensors: IoT telemetry controls")
    if st.button("Simulate ESP32 tick", icon=":material/play_arrow:", type="primary", width="stretch"):
        emitted = simulator.step()
        st.toast(f"Published {len(emitted)} MQTT packets", icon=":material/sensors:")

    st.toggle(
        "Auto-stream every 5s",
        key="auto_stream",
        help="Mirrors the ESP32 5-second MQTT publishing loop on the Overview page.",
    )

    if st.button("Empty all critical bins (>80%)", icon=":material/local_shipping:", width="stretch"):
        latest = storage.get_latest_readings()
        emptied = 0
        for bin_id, reading in latest.items():
            if reading.fill_level_pct > 80.0:
                storage.mark_bin_collected(bin_id, actor="sidebar_dispatch")
                emptied += 1
        if emptied:
            st.toast(f"Collected {emptied} critical bin(s)", icon=":material/check_circle:")
        else:
            st.toast("No critical bins currently exceed 80%", icon=":material/info:")

    open_alerts = storage.get_alerts(include_acknowledged=False)
    st.caption(f"Active unacknowledged alerts: **{len(open_alerts)}**")

pages = {
    "Operations": [
        st.Page("app_pages/overview.py", title="Fleet overview", icon=":material/dashboard:", default=True),
        st.Page("app_pages/bin_details.py", title="Bin diagnostics", icon=":material/analytics:"),
        st.Page("app_pages/route_and_alerts.py", title="Routes & alerts", icon=":material/route:"),
    ],
    "Hardware & Cloud": [
        st.Page("app_pages/hardware_and_docs.py", title="ESP32 & MQTT setup", icon=":material/memory:"),
    ],
}

pg = st.navigation(pages)
pg.run()
