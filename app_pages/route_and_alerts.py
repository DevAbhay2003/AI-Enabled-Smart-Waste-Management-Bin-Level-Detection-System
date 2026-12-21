"""Optimized collection route planner and active alert management."""

from __future__ import annotations

import pandas as pd
import pydeck as pdk
import streamlit as st

from src.analytics import estimate_time_to_full, optimize_collection_route
from src.dashboard_helpers import get_storage

storage = get_storage()

st.title("Collection route optimizer & alert center", icon=":material/route:")
st.caption(
    "Prioritize bins exceeding fill thresholds or nearing capacity, minimize truck distance, "
    "and manage municipal/campus alerts."
)

with st.container(border=True):
    st.subheader("Dispatch criteria", icon=":material/tune:")
    c1, c2 = st.columns(2)
    with c1:
        min_fill_pct = st.slider(
            "Include bins at or above fill level (%)",
            min_value=40,
            max_value=95,
            value=80,
            step=5,
            key="route_min_fill",
        )
    with c2:
        max_hours_to_full = st.slider(
            "Also include bins predicted full within (hours)",
            min_value=0.0,
            max_value=12.0,
            value=3.0,
            step=0.5,
            key="route_max_hours",
        )

bins = storage.get_bins()
latest = storage.get_latest_readings()
recent = storage.get_all_recent_readings(limit_per_bin=40)
forecasts = {bid: estimate_time_to_full(rs) for bid, rs in recent.items()}

plan = optimize_collection_route(
    bins=bins,
    latest_by_bin=latest,
    forecasts_by_bin=forecasts,
    min_fill_pct=float(min_fill_pct),
    max_hours_to_full=float(max_hours_to_full) if max_hours_to_full > 0 else None,
)

with st.container(horizontal=True):
    st.metric("Scheduled stops", f"{len(plan.stops)} / {len(bins)}", border=True)
    st.metric("Optimized distance", f"{plan.total_distance_km:.2f} km", border=True)
    st.metric("Baseline all-bin tour", f"{plan.baseline_distance_km:.2f} km", border=True)
    st.metric("Fuel & distance reduction", f"{plan.distance_saved_pct:.1f}%", border=True)
    st.metric("Est. route duration", f"{plan.estimated_minutes:.0f} min", border=True)

col_route_map, col_route_table = st.columns([3, 2])

with col_route_map:
    with st.container(border=True):
        st.subheader("Optimized pickup sequence", icon=":material/directions:")
        if not plan.stops:
            st.info("No bins currently meet the dispatch criteria. Lower the slider thresholds to preview a route.")
        else:
            stops_df = pd.DataFrame(plan.stops)
            depot_df = pd.DataFrame(
                [{"name": "Collection Depot", "latitude": plan.depot_lat, "longitude": plan.depot_lon}]
            )
            path_coords = [[plan.depot_lon, plan.depot_lat]]
            path_coords.extend([[s["longitude"], s["latitude"]] for s in plan.stops])
            path_coords.append([plan.depot_lon, plan.depot_lat])
            path_df = pd.DataFrame([{"name": "Collection loop", "path": path_coords}])

            deck = pdk.Deck(
                map_style=None,
                initial_view_state=pdk.ViewState(
                    latitude=float(stops_df["latitude"].mean()),
                    longitude=float(stops_df["longitude"].mean()),
                    zoom=14.0,
                ),
                layers=[
                    pdk.Layer(
                        "PathLayer",
                        id="route-loop-layer",
                        data=path_df,
                        get_path="path",
                        get_color=[15, 118, 110, 220],
                        width_min_pixels=4,
                    ),
                    pdk.Layer(
                        "ScatterplotLayer",
                        id="route-stops-layer",
                        data=stops_df,
                        get_position="[longitude, latitude]",
                        get_fill_color=[239, 68, 68, 230],
                        get_radius=75,
                        pickable=True,
                    ),
                    pdk.Layer(
                        "ScatterplotLayer",
                        id="depot-layer",
                        data=depot_df,
                        get_position="[longitude, latitude]",
                        get_fill_color=[2, 132, 199, 240],
                        get_radius=90,
                        pickable=True,
                    ),
                ],
                tooltip={
                    "html": "<b>Stop #{stop_order}: {bin_id}</b><br/>{name}<br/>Fill: {fill_level_pct}%",
                },
            )
            st.pydeck_chart(
                deck,
                height=360,
                alt="Map displaying the collection depot, ordered waste pickup stops, and optimized driving loop",
            )

with col_route_table:
    with st.container(border=True):
        st.subheader("Dispatch manifest & export", icon=":material/assignment:")
        if plan.stops:
            manifest_df = pd.DataFrame(plan.stops)[
                ["stop_order", "bin_id", "name", "fill_level_pct", "hours_to_full", "leg_distance_km"]
            ]
            st.dataframe(
                manifest_df,
                hide_index=True,
                alt="Ordered collection manifest with stop number, fill level, and leg distance",
                column_config={
                    "stop_order": st.column_config.NumberColumn("Stop #", format="%d"),
                    "bin_id": st.column_config.TextColumn("Bin ID"),
                    "name": st.column_config.TextColumn("Location"),
                    "fill_level_pct": st.column_config.ProgressColumn("Fill %", min_value=0, max_value=100, format="%.1f%%"),
                    "hours_to_full": st.column_config.NumberColumn("TTF (h)", format="%.1f"),
                    "leg_distance_km": st.column_config.NumberColumn("Leg (km)", format="%.2f"),
                },
            )
            csv_bytes = manifest_df.to_csv(index=False).encode("utf-8")
            with st.container(horizontal=True):
                st.download_button(
                    "Export GIS CSV",
                    data=csv_bytes,
                    file_name="smart_waste_route.csv",
                    mime="text/csv",
                    icon=":material/download:",
                )
                if plan.google_maps_url:
                    st.link_button(
                        "Open in Google Maps",
                        url=plan.google_maps_url,
                        icon=":material/open_in_new:",
                    )
        else:
            st.caption("No pickup manifest generated yet.")

with st.container(border=True):
    st.subheader("Notification & alert log", icon=":material/notifications_active:")
    show_all = st.toggle("Show acknowledged history", value=False, key="alerts_show_history")
    alerts = storage.get_alerts(include_acknowledged=show_all, limit=50)

    if not alerts:
        st.success("No active unacknowledged alerts. All monitored bins are within safe thresholds.", icon=":material/check_circle:")
    else:
        for alert in alerts:
            row_left, row_mid, row_right = st.columns([4, 1, 1])
            with row_left:
                color = "red" if alert.severity == "critical" else "orange"
                state_badge = ":green-badge[Acknowledged]" if alert.acknowledged else f":{color}-badge[{alert.severity.upper()}]"
                st.markdown(f"{state_badge} **{alert.alert_type}** · `{alert.created_at}`  \n{alert.message}")
            with row_mid:
                if not alert.acknowledged and st.button(
                    "Acknowledge",
                    key=f"ack_{alert.id}",
                    icon=":material/done:",
                    width="stretch",
                ):
                    storage.acknowledge_alert(alert.id, actor="dashboard_staff")
                    st.rerun()
            with row_right:
                if not alert.acknowledged and st.button(
                    "Collect bin",
                    key=f"collect_{alert.id}",
                    icon=":material/local_shipping:",
                    width="stretch",
                ):
                    storage.mark_bin_collected(alert.bin_id, actor="dashboard_crew")
                    st.rerun()
