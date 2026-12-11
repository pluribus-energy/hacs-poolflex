"""Config flow, reporting, a rejected token, opting out and removal, against mocked PoolFlex."""

import json

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.poolflex.const import API_BASE, DOMAIN

POWER = "sensor.pool_pump_power"
SWITCH = "switch.pool_pump"
ENROLL = f"{API_BASE}/api/enroll"
INGEST = f"{API_BASE}/api/oculus/ingest"
WITHDRAW = f"{API_BASE}/api/enroll/withdraw"


@pytest.fixture
async def ha(hass: HomeAssistant):
    await hass.config.async_set_time_zone("America/Puerto_Rico")
    hass.states.async_set(POWER, "1100", {"unit_of_measurement": "W", "device_class": "power", "friendly_name": "Pool pump power"})
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    return hass


def _entry(token: str | None = "pfu_test") -> MockConfigEntry:
    data = {"label": "Pool pump", "power_entity": POWER, "switch_entity": SWITCH}
    if token:
        data |= {"unit_id": "hacs-1234abcd", "token": token, "rejected": False}
    return MockConfigEntry(domain=DOMAIN, title="Pool pump", unique_id=POWER, data=data,
                           options={"schedule_on": "08:00:00", "schedule_off": "16:00:00"})


async def test_setup_without_reporting_sends_nothing(ha, aioclient_mock):
    r = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {
        "power_entity": POWER, "switch_entity": SWITCH, "pump_type": "fixed", "report": False})
    assert r["step_id"] == "schedule"
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"schedule_on": "08:00:00", "schedule_off": "08:00:00"})
    assert r["errors"] == {"base": "same_times"}
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"schedule_on": "08:00:00", "schedule_off": "16:00:00"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["options"] == {"pump_type": "fixed", "schedule_on": "08:00:00", "schedule_off": "16:00:00"}
    assert r["title"] == "Pool pump power" and "token" not in r["data"]
    await ha.async_block_till_done()
    assert aioclient_mock.call_count == 0
    assert ha.states.get("sensor.pool_pump_power_run_status") is not None
    assert ha.states.get("binary_sensor.pool_pump_power_reporting_to_poolflex") is None
    assert ha.states.get(SWITCH).state == "on"  # never touched


async def test_setup_with_code_enrolls_then_reports(ha, aioclient_mock):
    aioclient_mock.post(ENROLL, json={"ok": True, "unitId": "hacs-1234abcd", "token": "pfu_secret"})
    aioclient_mock.post(INGEST, json={"ok": True})
    r = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {
        "label": "Backyard pool", "power_entity": POWER, "pump_type": "fixed", "report": True})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"schedule_on": "08:00:00", "schedule_off": "16:00:00"})
    assert r["step_id"] == "report" and "getpoolflex.com/connect" in r["description_placeholders"]["connect_url"]
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"code": " pfx-abcd-2345 "})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"]["unit_id"] == "hacs-1234abcd"
    await ha.async_block_till_done()

    enroll = json.loads(aioclient_mock.mock_calls[0][2]) if isinstance(aioclient_mock.mock_calls[0][2], str) else aioclient_mock.mock_calls[0][2]
    assert enroll["program"] == "hacs-integration" and enroll["code"] == "PFX-ABCD-2345" and enroll["label"] == "Backyard pool"
    assert set(enroll["client"]) == {"ha_version", "integration_version"}

    report = [c for c in aioclient_mock.mock_calls if str(c[1]) == INGEST][0]
    body, headers = report[2], report[3]
    assert headers["Authorization"] == "Bearer pfu_secret"
    assert body["hostname"] == "hacs-1234abcd" and body["name"] == "Backyard pool" and body["device_class"] == "pump"
    assert body["timezone"] == "America/Puerto_Rico" and body["ha_url"] is None
    assert body["power_kw"] == 1.1 and body["schedule"] == {"on": "08:00", "off": "16:00"}
    assert body["history"]["step_s"] == 300 and 288 <= len(body["history"]["values"]) <= 289
    assert body["pump"] == {"type": "fixed", "power": "scheduled"}
    assert set(body) == {"hostname", "name", "device_class", "version", "timezone", "ha_url", "power_kw", "peak_kw",
                         "schedule", "pump", "history", "makeup", "generated_at", "errors"}
    assert ha.states.get("binary_sensor.backyard_pool_reporting_to_poolflex").state == "on"


async def test_bad_code_shows_error(ha, aioclient_mock):
    aioclient_mock.post(ENROLL, status=400, json={"error": "This code isn't valid."})
    r = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"power_entity": POWER, "pump_type": "fixed", "report": True})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"schedule_on": "08:00:00", "schedule_off": "16:00:00"})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"code": "PFX-AAAA-BBBB"})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {"code": "invalid_code"}


async def test_rejected_token_stops_reporting_and_raises_repair(ha, aioclient_mock):
    aioclient_mock.post(INGEST, status=401, json={"error": "Missing, invalid or revoked token"})
    entry = _entry()
    entry.add_to_hass(ha)
    await ha.config_entries.async_setup(entry.entry_id)
    await ha.async_block_till_done()
    assert entry.data["rejected"] is True
    assert ir.async_get(ha).async_get_issue(DOMAIN, f"token_rejected_{entry.entry_id}") is not None
    calls = aioclient_mock.call_count
    await entry.runtime_data.async_refresh()
    assert aioclient_mock.call_count == calls  # no more reports


@pytest.mark.parametrize("choice, delete_now", [("later", False), ("now", True)])
async def test_stop_reporting_withdraws(ha, aioclient_mock, choice, delete_now):
    aioclient_mock.post(INGEST, json={"ok": True})
    aioclient_mock.post(WITHDRAW, json={"ok": True, "full": True})
    entry = _entry()
    entry.add_to_hass(ha)
    await ha.config_entries.async_setup(entry.entry_id)
    await ha.async_block_till_done()
    r = await ha.config_entries.options.async_init(entry.entry_id)
    assert "stop_reporting" in r["menu_options"]
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "stop_reporting"})
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"delete": choice})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await ha.async_block_till_done()
    w = [c for c in aioclient_mock.mock_calls if str(c[1]) == WITHDRAW][0]
    assert w[2] == {"deleteNow": delete_now} and w[3]["Authorization"] == "Bearer pfu_test"
    assert "token" not in entry.data and "unit_id" not in entry.data
    reports = sum(1 for c in aioclient_mock.mock_calls if str(c[1]) == INGEST)
    await entry.runtime_data.async_refresh()
    assert sum(1 for c in aioclient_mock.mock_calls if str(c[1]) == INGEST) == reports


async def test_stop_reporting_offline_changes_nothing(ha, aioclient_mock):
    aioclient_mock.post(INGEST, json={"ok": True})
    aioclient_mock.post(WITHDRAW, status=503, json={"error": "down"})
    entry = _entry()
    entry.add_to_hass(ha)
    await ha.config_entries.async_setup(entry.entry_id)
    r = await ha.config_entries.options.async_init(entry.entry_id)
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "stop_reporting"})
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"delete": "later"})
    assert r["errors"] == {"base": "cannot_connect"} and entry.data["token"] == "pfu_test"


async def test_removing_the_pump_opts_out(ha, aioclient_mock):
    aioclient_mock.post(INGEST, json={"ok": True})
    aioclient_mock.post(WITHDRAW, json={"ok": True, "full": True})
    entry = _entry()
    entry.add_to_hass(ha)
    await ha.config_entries.async_setup(entry.entry_id)
    await ha.async_block_till_done()
    await ha.config_entries.async_remove(entry.entry_id)
    await ha.async_block_till_done()
    w = [c for c in aioclient_mock.mock_calls if str(c[1]) == WITHDRAW]
    assert len(w) == 1 and w[0][2] == {"deleteNow": False}


async def test_start_reporting_later_from_options(ha, aioclient_mock):
    aioclient_mock.post(ENROLL, json={"ok": True, "unitId": "hacs-99", "token": "pfu_new"})
    aioclient_mock.post(INGEST, json={"ok": True})
    entry = _entry(token=None)
    entry.add_to_hass(ha)
    await ha.config_entries.async_setup(entry.entry_id)
    r = await ha.config_entries.options.async_init(entry.entry_id)
    assert "start_reporting" in r["menu_options"]
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "start_reporting"})
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"code": "PFX-ABCD-2345"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await ha.async_block_till_done()
    assert entry.data["token"] == "pfu_new"
    assert any(str(c[1]) == INGEST and c[3]["Authorization"] == "Bearer pfu_new" for c in aioclient_mock.mock_calls)


async def test_variable_speed_pump_skips_the_schedule_and_reports_always_on(ha, aioclient_mock):
    aioclient_mock.post(ENROLL, json={"ok": True, "unitId": "hacs-1234abcd", "token": "pfu_secret"})
    aioclient_mock.post(INGEST, json={"ok": True})
    r = await ha.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {
        "power_entity": POWER, "switch_entity": SWITCH, "pump_type": "variable", "report": True})
    assert r["step_id"] == "report"  # no schedule step
    r = await ha.config_entries.flow.async_configure(r["flow_id"], {"code": "PFX-ABCD-2345"})
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["options"] == {"pump_type": "variable"}
    await ha.async_block_till_done()

    report = [c for c in aioclient_mock.mock_calls if str(c[1]) == INGEST][0][2]
    assert report["pump"] == {"type": "variable", "power": "always_on"}
    assert report["schedule"] == {"on": None, "off": None} and report["makeup"] is None
    status = ha.states.get("sensor.pool_pump_power_run_status")
    assert status.state == "learning" and status.attributes["pump_type"] == "variable"
    assert ha.states.get("sensor.pool_pump_power_ran_this_window").state == "unknown"
    assert ha.states.get(SWITCH).state == "on"  # never touched


async def test_changing_pump_type_in_options(ha, aioclient_mock):
    entry = _entry(token=None)
    entry.add_to_hass(ha)
    await ha.config_entries.async_setup(entry.entry_id)
    await ha.async_block_till_done()
    assert ha.states.get("sensor.pool_pump_run_status").attributes["pump_type"] == "fixed"  # older entries

    # To variable speed: no schedule step; the old schedule is kept for switching back.
    r = await ha.config_entries.options.async_init(entry.entry_id)
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "pump"})
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"power_entity": POWER, "pump_type": "variable"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"pump_type": "variable", "schedule_on": "08:00:00", "schedule_off": "16:00:00"}
    await ha.async_block_till_done()
    assert ha.states.get("sensor.pool_pump_run_status").state == "learning"

    # Back to fixed: the schedule step is pre-filled.
    r = await ha.config_entries.options.async_init(entry.entry_id)
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "pump"})
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"power_entity": POWER, "pump_type": "fixed"})
    assert r["step_id"] == "schedule"
    r = await ha.config_entries.options.async_configure(r["flow_id"], {"schedule_on": "09:00:00", "schedule_off": "17:00:00"})
    assert entry.options == {"pump_type": "fixed", "schedule_on": "09:00:00", "schedule_off": "17:00:00"}
