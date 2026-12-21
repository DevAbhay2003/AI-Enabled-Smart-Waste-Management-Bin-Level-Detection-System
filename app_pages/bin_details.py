"""Single-bin sensor diagnostics, predictive fill-rate chart, and Step 10 calibration tester."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src.analytics import estimate_time_to_full
from src.dashboard_helpers import get_simulator, get_storage, readings_to_dataframe
from src.models import classify_fill_status

storage = get_storage()
simulator = get_simulator()

st.title("Bin sensor diagnostics & calibration", icon=":material/analytics:")
st.caption("Inspect ultrasonic HC-SR04 readings, DHT11 environment trends, MQ-135 odor levels, and calibration accuracy.")

bins = storage.get_bins()
bin_lookup = {b.bin_id: b for b in bins}

selected_bin_id = st.selectbox(
    "Select bin node",
    options=[b.bin_id for b in bins],
    format_func=lambda bid: f"{bid} — {bin_lookup[bid].name} ({bin_lookup[bid].zone})",
    key="diag_bin_select",
)

bin_node = bin_lookup[selected_bin_id]
readings = storage.get_readings_for_bin(selected_bin_id, limit=80)
df = readings_to_dataframe(readings)
forecast = estimate_time_to_full(readings)

latest = readings[-1] if readings else None
status = classify_fill_status(latest.fill_level_pct) if latest else "normal"
badge_color = {"normal": "green", "warning": "orange", "critical": "red"}[status]
badge_text = {"normal": "Normal (<50%)", "warning": "Filling (50-80%)", "critical": "Critical (>80%)"}[status]

col_hdr, col_act = st.columns([3, 1])
with col_hdr:
    st.badge(badge_text, icon=":material/sensors:", color=badge_color)
with col_act:
    if st.button("Mark bin collected", icon=":material/cleaning_services:", width="stretch"):
        storage.mark_bin_collected(selected_bin_id, actor="diagnostics_operator")
        st.toast(f"{selected_bin_id} marked as collected", icon=":material/check_circle:")
        st.rerun()

if latest:
    ttf_str = (
        "Full now"
        if forecast.hours_to_full == 0
        else (f"{forecast.hours_to_full:.1f} h" if forecast.hours_to_full is not None else "Stable")
    )
    with st.container(horizontal=True):
        st.metric("Fill level", f"{latest.fill_level_pct:.1f}%", border=True)
        st.metric("Ultrasonic distance", f"{latest.distance_cm:.1f} cm", delta=f"Depth {bin_node.bin_depth_cm:.0f} cm", delta_color="off", border=True)
        st.metric("Fill rate", f"{forecast.fill_rate_pct_per_hour:.1f}% / h", delta=f"TTF: {ttf_str}", delta_color="off", border=True)
        st.metric("Temperature / Humidity", f"{latest.temp_c:.1f} °C", delta=f"{latest.humidity_pct:.0f}% RH", delta_color="off", border=True)
        st.metric("MQ-135 gas", f"{latest.gas_ppm:.0f} ppm", delta=f"Battery {latest.battery_pct:.0f}%", delta_color="off", border=True)

if not df.empty:
    col_left, col_right = st.columns(2)
    with col_left:
        with st.container(border=True):
            st.subheader("Fill level & distance trend", icon=":material/show_chart:")
            fill_chart = (
                alt.Chart(df)
                .mark_area(line={"color": "#0F766E"}, color="rgba(15, 118, 110, 0.18)")
                .encode(
                    x=alt.X("timestamp_dt:T", title="Timestamp"),
                    y=alt.Y("fill_level_pct:Q", title="Fill level (%)", scale=alt.Scale(domain=[0, 100])),
                    tooltip=["timestamp", "fill_level_pct", "distance_cm", "source"],
                )
            )
            limit_line = (
                alt.Chart(pd.DataFrame({"y": [80]}))
                .mark_rule(color="#DC2626", strokeDash=[4, 4])
                .encode(y="y:Q")
            )
            st.altair_chart(
                (fill_chart + limit_line).properties(height=300),
                alt="Time series area chart of bin fill percentage relative to the 80 percent alert threshold",
            )

    with col_right:
        with st.container(border=True):
            st.subheader("Decomposition & gas telemetry", icon=":material/air:")
            melted = df.melt(
                id_vars=["timestamp_dt"],
                value_vars=["temp_c", "humidity_pct", "gas_ppm"],
                var_name="sensor",
                value_name="value",
            )
            env_chart = (
                alt.Chart(melted)
                .mark_line(point=True)
                .encode(
                    x=alt.X("timestamp_dt:T", title="Timestamp"),
                    y=alt.Y("value:Q", title="Sensor value"),
                    color=alt.Color("sensor:N", title="Metric"),
                    tooltip=["timestamp_dt", "sensor", "value"],
                )
                .properties(height=300)
            )
            st.altair_chart(
                env_chart,
                alt="Time series line chart of temperature, humidity, and MQ-135 gas concentration",
            )

with st.container(border=True):
    st.subheader("Ultrasonic calibration & manual packet test (Step 10)", icon=":material/straighten:")
    st.caption(
        "Simulate known fill distances (e.g., 30 cm empty, 15 cm half-full, 5 cm full) "
        "to verify threshold transitions and alert triggers."
    )
    with st.form("calibration_form"):
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            test_dist = st.number_input(
                "Measured distance (cm)",
                min_value=0.0,
                max_value=float(bin_node.bin_depth_cm),
                value=4.5,
                step=0.5,
            )
        with c2:
            test_temp = st.number_input("Temperature (°C)", min_value=0.0, max_value=60.0, value=30.0, step=0.5)
        with c3:
            test_hum = st.number_input("Humidity (%)", min_value=0.0, max_value=100.0, value=62.0, step=1.0)
        with c4:
            test_gas = st.number_input("MQ-135 gas (ppm)", min_value=100.0, max_value=1000.0, value=280.0, step=10.0)

        submitted = st.form_submit_button("Publish calibration reading", icon=":material/send:", type="primary")
        if submitted:
            reading = simulator.inject_custom_reading(
                bin_id=selected_bin_id,
                distance_cm=test_dist,
                temp_c=test_temp,
                humidity_pct=test_hum,
                gas_ppm=test_gas,
                source="calibration_test",
            )
            st.toast(
                f"Recorded {reading.fill_level_pct:.1f}% ({reading.distance_cm:.1f} cm) for {selected_bin_id}",
                icon=":material/check:",
            )
            st.rerun()
