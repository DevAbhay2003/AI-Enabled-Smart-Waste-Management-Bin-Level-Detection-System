"""Live fleet overview: KPIs, multi-bin PyDeck map, fill-level chart, and alert actions."""

from __future__ import annotations

import altair as alt
import pandas as pd
import pydeck as pdk
import streamlit as st

from src.analytics import optimize_collection_route
from src.dashboard_helpers import build_fleet_dataframe, get_simulator, get_storage

storage = get_storage()
simulator = get_simulator()

st.title("Smart waste management & bin level detection", icon=":material/delete_sweep:")
st.caption(
    "Real-time ultrasonic fill-level telemetry (HC-SR04 + DHT11 + MQ-135) "
    "across campus and municipal zones."
)

zone_options = ["All zones"] + sorted({b.zone for b in storage.get_bins()})
selected_zone = st.segmented_control(
    "Filter by zone",
    options=zone_options,
    default="All zones",
    key="overview_zone_filter",
)


def _render_overview_body() -> None:
    if st.session_state.get("auto_stream", False):
        simulator.step()

    df, forecasts = build_fleet_dataframe(storage)
    if selected_zone and selected_zone != "All zones":
        view_df = df[df["zone"] == selected_zone].copy()
    else:
        view_df = df.copy()

    open_alerts = storage.get_alerts(include_acknowledged=False)
    critical_count = int((view_df["status"] == "critical").sum())
    warning_count = int((view_df["status"] == "warning").sum())
    avg_fill = float(view_df["fill_level_pct"].mean()) if not view_df.empty else 0.0

    # Optimize route across full fleet to report distance savings KPI.
    bins = storage.get_bins()
    latest = storage.get_latest_readings()
    route_plan = optimize_collection_route(bins, latest, forecasts)

    with st.container(horizontal=True):
        st.metric("Monitored bins", str(len(view_df)), border=True)
        st.metric(
            "Critical (>80%)",
            str(critical_count),
            delta=f"{warning_count} filling" if warning_count else "0 filling",
            delta_color="off",
            border=True,
        )
        st.metric("Average fill level", f"{avg_fill:.1f}%", border=True)
        st.metric(
            "Route savings",
            f"{route_plan.distance_saved_pct:.0f}%",
            delta=f"{route_plan.total_distance_km:.1f} km vs {route_plan.baseline_distance_km:.1f} km",
            delta_color="normal",
            border=True,
        )

    if open_alerts:
        critical_bins = ", ".join(sorted({a.bin_id for a in open_alerts if a.alert_type == "BIN_FULL"}))
        if critical_bins:
            st.warning(
                f"Pickup alert: **{critical_bins}** exceeded 80% capacity. "
                "Dispatch collection crew or acknowledge on the Routes & alerts page.",
                icon=":material/warning:",
            )

    col_map, col_chart = st.columns([3, 2])
    with col_map:
        with st.container(border=True):
            st.subheader("Geolocation map", icon=":material/map:")
            st.caption("Green <50% · Amber 50–80% · Red >80% · Teal path = optimized pickup route")
            map_df = view_df.copy()
            map_df["radius"] = 35 + map_df["fill_level_pct"] * 0.6
            map_df["hours_label"] = map_df["hours_to_full"].apply(
                lambda h: "Full now" if h == 0 else (f"{h:.1f} h" if pd.notna(h) else "Stable")
            )

            layers = [
                pdk.Layer(
                    "ScatterplotLayer",
                    id="smart-bins-layer",
                    data=map_df,
                    get_position="[longitude, latitude]",
                    get_fill_color="color_rgba",
                    get_radius="radius",
                    pickable=True,
                    stroked=True,
                    get_line_color=[15, 23, 42, 180],
                    line_width_min_pixels=1.5,
                )
            ]

            if route_plan.stops:
                path_coords = [[route_plan.depot_lon, route_plan.depot_lat]]
                path_coords.extend([[s["longitude"], s["latitude"]] for s in route_plan.stops])
                path_coords.append([route_plan.depot_lon, route_plan.depot_lat])
                route_df = pd.DataFrame([{"name": "Optimized pickup route", "path": path_coords}])
                layers.append(
                    pdk.Layer(
                        "PathLayer",
                        id="optimized-route-layer",
                        data=route_df,
                        get_path="path",
                        get_color=[15, 118, 110, 210],
                        width_min_pixels=3,
                    )
                )

            center_lat = float(map_df["latitude"].mean()) if not map_df.empty else 12.9716
            center_lon = float(map_df["longitude"].mean()) if not map_df.empty else 77.5946
            deck = pdk.Deck(
                map_style=None,
                initial_view_state=pdk.ViewState(latitude=center_lat, longitude=center_lon, zoom=14.2, pitch=20),
                layers=layers,
                tooltip={
                    "html": "<b>{bin_id} — {name}</b><br/>Fill: {fill_level_pct}% ({distance_cm} cm)<br/>"
                    "Temp: {temp_c} °C · Gas: {gas_ppm} ppm<br/>Est. to full: {hours_label}",
                    "style": {"backgroundColor": "#0F172A", "color": "#F8FAFC"},
                },
            )
            st.pydeck_chart(
                deck,
                height=380,
                alt="Interactive campus map showing smart waste bin locations color-coded by fill level and optimized pickup route",
            )

    with col_chart:
        with st.container(border=True):
            st.subheader("Fill level by bin", icon=":material/bar_chart:")
            color_scale = alt.Scale(
                domain=["normal", "warning", "critical"],
                range=["#22C55E", "#F59E0B", "#EF4444"],
            )
            bars = (
                alt.Chart(view_df)
                .mark_bar(cornerRadiusEnd=4)
                .encode(
                    x=alt.X("fill_level_pct:Q", title="Fill level (%)", scale=alt.Scale(domain=[0, 100])),
                    y=alt.Y("bin_id:N", title="Bin ID", sort="-x"),
                    color=alt.Color("status:N", scale=color_scale, legend=None),
                    tooltip=["bin_id", "name", "fill_level_pct", "distance_cm", "gas_ppm"],
                )
            )
            threshold_rule = (
                alt.Chart(pd.DataFrame({"x": [80]}))
                .mark_rule(color="#DC2626", strokeDash=[4, 4])
                .encode(x="x:Q")
            )
            st.altair_chart(
                (bars + threshold_rule).properties(height=380),
                alt="Horizontal bar chart comparing fill percentages across waste bins against the 80 percent alert threshold",
            )

    with st.container(border=True):
        st.subheader("Live sensor fleet table", icon=":material/table_chart:")
        display_df = view_df[
            [
                "bin_id",
                "name",
                "zone",
                "waste_type",
                "fill_level_pct",
                "distance_cm",
                "temp_c",
                "humidity_pct",
                "gas_ppm",
                "battery_pct",
                "hours_to_full",
                "status_label",
            ]
        ].sort_values("fill_level_pct", ascending=False)

        st.dataframe(
            display_df,
            hide_index=True,
            alt="Latest ultrasonic, environmental, and battery readings for each monitored waste bin",
            column_config={
                "bin_id": st.column_config.TextColumn("Bin ID"),
                "name": st.column_config.TextColumn("Location"),
                "zone": st.column_config.TextColumn("Zone"),
                "waste_type": st.column_config.TextColumn("Stream"),
                "fill_level_pct": st.column_config.ProgressColumn(
                    "Fill %", min_value=0, max_value=100, format="%.1f%%"
                ),
                "distance_cm": st.column_config.NumberColumn("Distance (cm)", format="%.1f cm"),
                "temp_c": st.column_config.NumberColumn("Temp (°C)", format="%.1f"),
                "humidity_pct": st.column_config.NumberColumn("Humidity (%)", format="%.1f"),
                "gas_ppm": st.column_config.NumberColumn("MQ-135 (ppm)", format="%.0f"),
                "battery_pct": st.column_config.NumberColumn("Battery (%)", format="%.1f%%"),
                "hours_to_full": st.column_config.NumberColumn("Est. to full (h)", format="%.1f h"),
                "status_label": st.column_config.TextColumn("Status"),
            },
        )


if st.session_state.get("auto_stream", False):

    @st.fragment(run_every=5)
    def live_overview_fragment() -> None:
        _render_overview_body()

    live_overview_fragment()
else:
    _render_overview_body()
