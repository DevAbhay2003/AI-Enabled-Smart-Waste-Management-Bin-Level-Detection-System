"""End-to-end UI behavior tests across all Streamlit pages using AppTest."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from src.simulator import SmartBinSimulator
from src.storage import WasteStorage

ENTRYPOINT = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")


def _init_isolated_app(tmp_path: Path) -> AppTest:
    store = WasteStorage(db_path=tmp_path / "ui_test.db")
    sim = SmartBinSimulator(store, seed=99)
    at = AppTest.from_file(ENTRYPOINT, default_timeout=10)
    at.session_state["storage"] = store
    at.session_state["simulator"] = sim
    return at


def test_overview_page_and_simulator_button(tmp_path: Path) -> None:
    at = _init_isolated_app(tmp_path).run()
    assert not at.exception
    assert len(at.metric) >= 4

    # Click "Simulate ESP32 tick" in sidebar
    at.sidebar.button[0].click().run()
    assert not at.exception
    assert len(at.session_state["simulator"].recent_packets()) >= 8


def test_bin_diagnostics_calibration_form(tmp_path: Path) -> None:
    at = _init_isolated_app(tmp_path).run()
    at.switch_page("app_pages/bin_details.py").run()
    assert not at.exception

    # Adjust calibration distance to 4.0 cm (86.7% full) and submit
    at.number_input[0].set_value(4.0)
    at.button(key="FormSubmitter:calibration_form-Publish calibration reading").click().run()
    assert not at.exception

    latest = at.session_state["storage"].get_latest_readings()["BIN-01"]
    assert latest.distance_cm == 4.0
    assert latest.fill_level_pct > 80.0


def test_routes_alerts_and_hardware_pages(tmp_path: Path) -> None:
    at = _init_isolated_app(tmp_path).run()
    at.switch_page("app_pages/route_and_alerts.py").run()
    assert not at.exception
    assert len(at.metric) >= 5

    at.switch_page("app_pages/hardware_and_docs.py").run()
    assert not at.exception
    assert len(at.table) >= 1
