"""End to end against a local site (not run by default):

    POOLFLEX_API_BASE=http://127.0.0.1:3009 POOLFLEX_E2E_CODE=PFX-... uv run pytest tests/e2e_local.py
"""

import os

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.poolflex.const import API_BASE, DOMAIN

pytestmark = pytest.mark.skipif(not os.environ.get("POOLFLEX_E2E_CODE"), reason="needs POOLFLEX_E2E_CODE")


@pytest.fixture(autouse=True)
def allow_localhost(socket_enabled):
    yield


async def fleet(hass):
    async with async_get_clientsession(hass).get(f"{API_BASE}/api/oculus/fleet") as r:
        return {d["hostname"]: d for d in (await r.json())["devices"]}


async def test_enroll_report_and_opt_out(hass):
    assert API_BASE.startswith(("http://localhost", "http://127.0.0.1"))
    await hass.config.async_set_time_zone("America/Puerto_Rico")
    hass.states.async_set("sensor.e2e_pump_power", "1100", {"unit_of_measurement": "W", "device_class": "power"})
    await hass.async_block_till_done()

    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "label": "E2E pool", "power_entity": "sensor.e2e_pump_power",
        "schedule_on": "08:00:00", "schedule_off": "16:00:00", "report": True})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"code": os.environ["POOLFLEX_E2E_CODE"].lower()})
    assert r["type"] is FlowResultType.CREATE_ENTRY, r
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    unit = entry.data["unit_id"]
    print("enrolled", unit)
    assert entry.runtime_data.last_report_ok and entry.runtime_data.last_report_error is None

    d = (await fleet(hass))[unit]
    print("fleet:", d["name"], d["status"], d["powerKw"], d["source"], d["scheduleOn"], d["scheduleOff"], d["timezone"])
    assert d["source"] == "hacs-integration" and d["powerKw"] == 1.1 and d["name"] == "E2E pool"
    assert (d["scheduleOn"], d["scheduleOff"], d["timezone"]) == ("08:00", "16:00", "America/Puerto_Rico")

    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "stop_reporting"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"delete": "later"})
    assert r["type"] is FlowResultType.CREATE_ENTRY, r
    await hass.async_block_till_done()
    d = (await fleet(hass))[unit]
    print("after opt-out:", d["optedOut"])
    assert d["optedOut"] and d["optedOut"]["deleteAfter"]
    assert "token" not in entry.data
