"""Diagnostics: the pump's settings and the last report, with the token redacted."""

from __future__ import annotations

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import PoolFlexConfigEntry
from .const import CONF_TOKEN


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: PoolFlexConfigEntry) -> dict:
    c = entry.runtime_data
    data = c.data or {}
    report = c.telemetry(data, None, None, hass.config.time_zone) if c.enrolled and data else None
    return {
        "entry": {"data": async_redact_data(dict(entry.data), {CONF_TOKEN}), "options": dict(entry.options)},
        "run": data.get("run"), "makeup": data.get("makeup"),
        "last_report_ok": c.last_report_ok, "last_report_error": c.last_report_error,
        "report_preview": report,
    }
