"""Fixtures for the Home Assistant integration tests."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from custom_components.utility_tariff_assistant.const import (
    ACTIVE_TITLE,
    ACTIVE_UNIQUE_ID,
    CONF_ACTIVE_ENTRY,
    CONF_KIND,
    CONF_SLUG,
    KIND_ACTIVE,
    KIND_PLAN,
    CONF_BILLING_DAY,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    CONF_PLAN,
    CONF_PLAN_SOURCE,
    CONF_SOURCE,
    DOMAIN,
    SOURCE_PASTE,
)

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

PLAN_FILE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "solarmax.json"  # as checked on a bill
IMPORT = "sensor.grid_import"
EXPORT = "sensor.grid_export"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


KNOWN_METERS: list[dict] = []  # what the library's plans/meters.json serves in tests (none, unless a test sets it)


@pytest.fixture(autouse=True)
def no_known_meters(monkeypatch):
    """Setup's sensor suggestions read the library's known systems: tests never touch the network."""
    from custom_components.utility_tariff_assistant import meters

    async def fetch(hass):
        return list(KNOWN_METERS)

    monkeypatch.setattr(meters, "async_fetch_known_meters", fetch)
    yield
    KNOWN_METERS.clear()


HEATING_ZONES: dict[str, dict] = {}  # what the library's AEMO heating values table serves in tests


@pytest.fixture(autouse=True)
def no_heating_zones(monkeypatch):
    """The gas forms and the Gas Tariff read the library's Victorian heating value zones: never the network."""
    from custom_components.utility_tariff_assistant import config_flow, plan_source

    async def fetch(hass):
        return dict(HEATING_ZONES)

    monkeypatch.setattr(plan_source, "async_fetch_heating_zones", fetch)
    monkeypatch.setattr(config_flow, "async_fetch_heating_zones", fetch)
    yield
    HEATING_ZONES.clear()


@pytest.fixture(autouse=True)
async def settle(hass):
    """Let what a test started finish (an options change's reload) before the lingering-timer check."""
    yield
    await hass.async_block_till_done()


@pytest.fixture(autouse=True)
def clean_config_folder(hass):
    """The test config folder is shared: no folder of ours left from another test (UTA writes none since v2.0.0b12)."""
    folder = Path(hass.config.config_dir) / "utility_tariff_assistant"
    shutil.rmtree(folder, ignore_errors=True)
    yield
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def plan_data() -> dict:
    return json.loads(PLAN_FILE.read_text(encoding="utf-8"))


@pytest.fixture
async def sydney(hass):
    await hass.config.async_set_time_zone("Australia/Sydney")
    hass.config.currency = "AUD"
    hass.config.country = "AU"


SLUG = "uta_covau_solarmaxtou"


@pytest.fixture
def entry(hass, plan_data) -> MockConfigEntry:
    """A plan entry (version 2): CovaU SolarMax, pasted."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="CovaU - SolarMax TOU",
        data={CONF_KIND: KIND_PLAN, CONF_SLUG: SLUG},
        options={CONF_PLAN: plan_data, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def hub(hass, entry) -> MockConfigEntry:
    """Active tariff, with `entry` in use and the grid energy sensors."""
    hub = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title=ACTIVE_TITLE,
        unique_id=ACTIVE_UNIQUE_ID,
        data={CONF_KIND: KIND_ACTIVE},
        options={
            CONF_ACTIVE_ENTRY: entry.entry_id,
            CONF_IMPORT_SENSOR: IMPORT,
            CONF_EXPORT_SENSOR: EXPORT,
            CONF_BILLING_DAY: 15,
        },
    )
    hub.add_to_hass(hass)
    return hub


@pytest.fixture
def legacy_entry(hass, plan_data) -> MockConfigEntry:
    """A version 1 entry: metered its own energy sensors, named by the user."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        title="Electricity",
        data={},
        options={
            CONF_PLAN: plan_data,
            CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE},
            CONF_IMPORT_SENSOR: IMPORT,
            CONF_EXPORT_SENSOR: EXPORT,
            CONF_BILLING_DAY: 15,
        },
    )
    entry.add_to_hass(hass)
    return entry


def mock_library(aioclient_mock, entries: list[dict], fuel: str = "electricity") -> None:
    """Serve these index entries as the library's split index (manifest + parts) and plan ID lookup, as
    scripts/build_index.py writes them. Gas has its own index under plans/index/gas/."""
    import json
    import sys
    from pathlib import Path

    from custom_components.utility_tariff_assistant.const import LIBRARY_BASE_URL, LIBRARY_MANIFESTS

    scripts = str(Path(__file__).resolve().parent.parent / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import build_index  # noqa: PLC0415

    folder = {"gas": "plans/index/gas", "water": "plans/index/water"}.get(fuel, "plans/index")
    parts, files = build_index.split(entries, folder)
    aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_MANIFESTS[fuel], text=json.dumps({"parts": parts}))
    for name, part in files.items():
        aioclient_mock.get(f"{LIBRARY_BASE_URL}{folder}/{name}", text=json.dumps({"plans": part}))
    for name, table in build_index.id_files(entries).items():  # the plan ID lookup
        aioclient_mock.get(f"{LIBRARY_BASE_URL}{folder}/ids/{name}", text=json.dumps({"plans": table}))


async def through_meters(hass, result, **sensors):
    """The first plan asks for Active tariff's energy sensors before its entry is made: answer that step."""
    assert result["step_id"] == "meters", result
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"billing_mode": "monthly", "billing_day": 1, "billing_every": 28, **sensors}
    )
