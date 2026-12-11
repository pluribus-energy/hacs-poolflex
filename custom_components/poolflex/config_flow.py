"""Setup and options for one pump.

Setup asks for the pump's power sensor (and, optionally, its switch), its type, its schedule
(fixed-speed pumps only: a variable-speed pump runs on its own controller's schedule), and
whether to report to PoolFlex. Reporting is off unless the owner ticks it and enters the
code PoolFlex emailed them after signing up at getpoolflex.com/connect.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import api
from .const import (
    CONF_CODE, CONF_LABEL, CONF_OFF, CONF_ON, CONF_POWER, CONF_PUMP_TYPE, CONF_REPORT, CONF_SWITCH,
    CONF_TOKEN, CONF_UNIT_ID, CONNECT_URL, DOMAIN, ISSUE_TOKEN_REJECTED, PRIVACY_URL, PUMP_FIXED,
    PUMP_TYPES, PUMP_VARIABLE, VERSION,
)

_LOGGER = logging.getLogger(__name__)
CODE_RE = re.compile(r"^[A-Z0-9-]{8,20}$")


def _pump_schema(d: dict) -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_POWER, default=d.get(CONF_POWER, vol.UNDEFINED)): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor", device_class="power")),
        vol.Optional(CONF_SWITCH, description={"suggested_value": d.get(CONF_SWITCH)}): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="switch")),
        vol.Required(CONF_PUMP_TYPE, default=d.get(CONF_PUMP_TYPE, PUMP_FIXED)): selector.SelectSelector(
            selector.SelectSelectorConfig(options=PUMP_TYPES, translation_key=CONF_PUMP_TYPE,
                                          mode=selector.SelectSelectorMode.LIST)),
    })


def _schedule_schema(d: dict) -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_ON, default=d.get(CONF_ON, "08:00:00")): selector.TimeSelector(),
        vol.Required(CONF_OFF, default=d.get(CONF_OFF, "16:00:00")): selector.TimeSelector(),
    })


def _schedule_errors(user_input: dict) -> dict[str, str]:
    return {"base": "same_times"} if user_input[CONF_ON][:5] == user_input[CONF_OFF][:5] else {}


def _code_schema() -> vol.Schema:
    return vol.Schema({vol.Required(CONF_CODE): selector.TextSelector()})


def _placeholders() -> dict[str, str]:
    return {"connect_url": CONNECT_URL, "privacy_url": PRIVACY_URL}


async def _enroll(hass: HomeAssistant, code: str, label: str) -> tuple[dict, dict[str, str]]:
    """Redeems the code. Returns ({unit_id, token}, {}) or ({}, errors)."""
    code = code.strip().upper()
    if not CODE_RE.match(code):
        return {}, {CONF_CODE: "invalid_code"}
    try:
        unit_id, token = await api.enroll(
            async_get_clientsession(hass), code, label, {"ha_version": HA_VERSION, "integration_version": VERSION})
    except api.PoolFlexError as e:
        if e.status in (400, 404, 409, 410):
            return {}, {CONF_CODE: "invalid_code"}
        if e.status == 429:
            return {}, {"base": "rate_limited"}
        _LOGGER.warning("Enrollment failed: %s", e)
        return {}, {"base": "cannot_connect"}
    return {CONF_UNIT_ID: unit_id, CONF_TOKEN: token, "rejected": False}, {}


class PoolFlexConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._options: dict[str, Any] = {}
        self._report = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_POWER])
            self._abort_if_unique_id_configured()
            st = self.hass.states.get(user_input[CONF_POWER])
            self._data = {
                CONF_LABEL: (user_input.get(CONF_LABEL) or "").strip()
                or (st.name if st else "") or "Pool pump",
                CONF_POWER: user_input[CONF_POWER],
                CONF_SWITCH: user_input.get(CONF_SWITCH),
            }
            self._options = {CONF_PUMP_TYPE: user_input[CONF_PUMP_TYPE]}
            self._report = bool(user_input.get(CONF_REPORT))
            if user_input[CONF_PUMP_TYPE] == PUMP_FIXED:
                return await self.async_step_schedule()
            return await self._after_pump()
        schema = vol.Schema({vol.Optional(CONF_LABEL): selector.TextSelector()}).extend(_pump_schema({}).schema)
        schema = schema.extend({vol.Required(CONF_REPORT, default=False): selector.BooleanSelector()})
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_schedule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _schedule_errors(user_input)
            if not errors:
                self._options.update({CONF_ON: user_input[CONF_ON], CONF_OFF: user_input[CONF_OFF]})
                return await self._after_pump()
        return self.async_show_form(step_id="schedule", data_schema=_schedule_schema({}), errors=errors)

    async def _after_pump(self) -> ConfigFlowResult:
        if self._report:
            return await self.async_step_report()
        return self._create()

    async def async_step_report(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            enrolled, errors = await _enroll(self.hass, user_input[CONF_CODE], self._data[CONF_LABEL])
            if not errors:
                self._data.update(enrolled)
                return self._create()
        return self.async_show_form(step_id="report", data_schema=_code_schema(), errors=errors,
                                    description_placeholders=_placeholders())

    def _create(self) -> ConfigFlowResult:
        return self.async_create_entry(title=self._data[CONF_LABEL], data=self._data, options=self._options)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return PoolFlexOptionsFlow()


class PoolFlexOptionsFlow(OptionsFlow):
    """Change the pump and schedule; start or stop reporting."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        reporting = bool(self.config_entry.data.get(CONF_TOKEN)) and not self.config_entry.data.get("rejected")
        return self.async_show_menu(step_id="init", menu_options=["pump", "stop_reporting" if reporting else "start_reporting"])

    async def async_step_pump(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        conf = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            self.hass.config_entries.async_update_entry(self.config_entry, data={
                **self.config_entry.data, CONF_POWER: user_input[CONF_POWER], CONF_SWITCH: user_input.get(CONF_SWITCH)})
            # Keep the schedule when switching to variable speed, so switching back pre-fills it.
            self._new = {**self.config_entry.options, CONF_PUMP_TYPE: user_input[CONF_PUMP_TYPE]}
            if user_input[CONF_PUMP_TYPE] == PUMP_FIXED:
                return await self.async_step_schedule()
            return self.async_create_entry(data=self._new)
        return self.async_show_form(step_id="pump", data_schema=_pump_schema(conf))

    async def async_step_schedule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _schedule_errors(user_input)
            if not errors:
                return self.async_create_entry(data={**self._new, CONF_ON: user_input[CONF_ON], CONF_OFF: user_input[CONF_OFF]})
        return self.async_show_form(step_id="schedule", data_schema=_schedule_schema(dict(self.config_entry.options)),
                                    errors=errors)

    async def async_step_start_reporting(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            enrolled, errors = await _enroll(self.hass, user_input[CONF_CODE], self.config_entry.title)
            if not errors:
                self.hass.config_entries.async_update_entry(self.config_entry, data={**self.config_entry.data, **enrolled})
                ir.async_delete_issue(self.hass, DOMAIN, f"{ISSUE_TOKEN_REJECTED}_{self.config_entry.entry_id}")
                return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(step_id="start_reporting", data_schema=_code_schema(), errors=errors,
                                    description_placeholders=_placeholders())

    async def async_step_stop_reporting(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await api.withdraw(async_get_clientsession(self.hass), self.config_entry.data[CONF_TOKEN],
                                   delete_now=user_input["delete"] == "now")
            except api.TokenRejected:
                pass  # already revoked on PoolFlex's side: nothing left to withdraw
            except api.PoolFlexError as e:
                _LOGGER.warning("Opt-out failed: %s", e)
                errors["base"] = "cannot_connect"
            if not errors:
                data = {k: v for k, v in self.config_entry.data.items() if k not in (CONF_TOKEN, CONF_UNIT_ID, "rejected")}
                self.hass.config_entries.async_update_entry(self.config_entry, data=data)
                return self.async_create_entry(data=dict(self.config_entry.options))
        schema = vol.Schema({vol.Required("delete", default="later"): selector.SelectSelector(
            selector.SelectSelectorConfig(options=["later", "now"], translation_key="delete"))})
        return self.async_show_form(step_id="stop_reporting", data_schema=schema, errors=errors)
