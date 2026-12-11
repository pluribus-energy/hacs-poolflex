"""Measures the pump every minute and, only when the owner opted in, reports it to PoolFlex.

Observe-only (phase 1): the pump switch is never touched. The makeup decision is still
made at each window's end, as the PoolFlex agent makes it, and reported as "unsupported"
when the run was short, since this integration doesn't extend runs yet.

A variable-speed pump runs on its own controller's schedule, so it has no window here:
its run status is "learning" until its expected run can be learned from its power
(docs/hacs-integration-plan.md, "Pump types"), and no makeup is ever decided for it.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone
from functools import partial

from homeassistant.components.recorder import get_instance, history
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import api, core
from .const import (
    CONF_LABEL, CONF_OFF, CONF_ON, CONF_POWER, CONF_PUMP_TYPE, CONF_TOKEN, CONF_UNIT_ID, DOMAIN,
    HISTORY_S, ISSUE_TOKEN_REJECTED, PUMP_FIXED, PUMP_VARIABLE, STEP_S, UPDATE_INTERVAL_S, VERSION,
)

_LOGGER = logging.getLogger(__name__)


def hhmm(value: str | None) -> str | None:
    """"07:00:00" (TimeSelector) → "07:00"."""
    return value[:5] if value else None


class PoolFlexCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN} {entry.title}", update_interval=timedelta(seconds=UPDATE_INTERVAL_S))
        self.entry = entry
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._saved: dict | None = None
        self.last_report_ok: float | None = None
        self.last_report_error: str | None = None

    # ------------------------------------------------------------------ config

    @property
    def conf(self) -> dict:
        return {**self.entry.data, **self.entry.options}

    @property
    def pump_type(self) -> str:
        """Entries made before pump types are fixed speed."""
        return PUMP_VARIABLE if self.conf.get(CONF_PUMP_TYPE) == PUMP_VARIABLE else PUMP_FIXED

    @property
    def enrolled(self) -> bool:
        return bool(self.entry.data.get(CONF_TOKEN))

    async def _saved_state(self) -> dict:
        if self._saved is None:
            self._saved = await self._store.async_load() or {}
        return self._saved

    # ------------------------------------------------------------- measuring

    async def _points(self, entity: str, start: float, now: float) -> list[tuple[float, float | None]]:
        """Recorded changes of the power sensor since `start`, as (time, kW)."""
        start_dt = datetime.fromtimestamp(start, timezone.utc)
        end_dt = datetime.fromtimestamp(now + 1, timezone.utc)
        rows = await get_instance(self.hass).async_add_executor_job(
            partial(history.state_changes_during_period, self.hass, start_dt, end_dt, entity,
                    no_attributes=True, include_start_time_state=True)
        )
        unit = self._unit(entity)
        pts = [(s.last_changed.timestamp(), core.to_kw(s.state, unit)) for s in rows.get(entity, [])]
        pts.sort(key=lambda p: p[0])
        return pts

    def _unit(self, entity: str) -> str | None:
        st = self.hass.states.get(entity)
        return st.attributes.get("unit_of_measurement") if st else None

    async def _async_update_data(self) -> dict:
        conf = self.conf
        now = time.time()
        tz = self.hass.config.time_zone
        power = conf[CONF_POWER]
        start = math.floor((now - HISTORY_S) / STEP_S) * STEP_S
        points = await self._points(power, start, now)
        series = core.bucket_series(points, start, now, STEP_S)
        st = self.hass.states.get(power)
        power_kw = core.to_kw(st.state, self._unit(power)) if st else None

        raw = [v for t, v in points if v is not None and t >= start]
        before = [v for t, v in points if t < start]
        if before and before[-1] is not None:
            raw.append(before[-1])
        if power_kw is not None:
            raw.append(power_kw)
        if self.pump_type == PUMP_VARIABLE:
            on = off = None
            status = {"status": "learning", "ran_min": None}
            makeup = None
        else:
            on, off = hhmm(conf.get(CONF_ON)), hhmm(conf.get(CONF_OFF))
            status = core.run_status(on, off, tz, series, STEP_S, now)
            makeup = await self._makeup(on, off, tz, series, power_kw, now)

        data = {
            "power_kw": power_kw, "peak_kw": round(max(raw), 4) if raw else None,
            "run": status, "makeup": makeup, "series": series, "start": start, "now": now,
        }
        if self.enrolled and not self.entry.data.get("rejected"):
            await self._report(data, on, off, tz)
        return data

    async def _makeup(self, on, off, tz, series, power_kw, now) -> dict | None:
        """Decide once per window, from 90 s before its end to 3 h after (as the agent does)."""
        saved = await self._saved_state()
        decided = set(saved.get("decided") or [])
        due = [w for w in core.windows(on, off, tz, now)
               if w["date"] not in decided and w["end"] - core.DECIDE_BEFORE_S <= now < w["end"] + core.DECIDE_UNTIL_S]
        if due:
            d = core.decide(due[-1], series, STEP_S, power_kw, now)
            if d["state"] == "running":
                # Observe-only: the run was short, but this integration can't extend it.
                d = {**d, "state": "unsupported", "until": None}
            saved["makeup"] = d
            saved["decided"] = sorted(decided | {due[-1]["date"]})[-14:]
            await self._store.async_save(saved)
        return saved.get("makeup")

    # -------------------------------------------------------------- reporting

    def telemetry(self, data: dict, on: str | None, off: str | None, tz: str) -> dict:
        """The PoolFlex agent's report shape (AgentTelemetry), minus anything about the HA install."""
        return {
            "hostname": self.entry.data[CONF_UNIT_ID],
            "name": self.conf.get(CONF_LABEL) or self.entry.title,
            "device_class": "pump",
            "version": f"hacs-{VERSION}",
            "timezone": tz,
            "ha_url": None,
            "power_kw": data["power_kw"],
            "peak_kw": data["peak_kw"],
            "schedule": {"on": on, "off": off},
            "pump": {"type": self.pump_type, "power": "always_on" if self.pump_type == PUMP_VARIABLE else "scheduled"},
            "history": {"start": data["start"], "step_s": STEP_S, "values": [v for _, v in data["series"]]},
            "makeup": data["makeup"],
            "generated_at": data["now"],
            "errors": [],
        }

    async def _report(self, data: dict, on, off, tz) -> None:
        session = async_get_clientsession(self.hass)
        try:
            await api.report(session, self.entry.data[CONF_TOKEN], self.telemetry(data, on, off, tz))
        except api.TokenRejected:
            _LOGGER.warning("PoolFlex rejected this pump's token; reporting stopped")
            self.last_report_error = "Token rejected"
            self.hass.config_entries.async_update_entry(self.entry, data={**self.entry.data, "rejected": True})
            ir.async_create_issue(
                self.hass, DOMAIN, f"{ISSUE_TOKEN_REJECTED}_{self.entry.entry_id}", is_fixable=False,
                severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_TOKEN_REJECTED,
                translation_placeholders={"pump": self.entry.title},
            )
            return
        except api.PoolFlexError as e:
            # Not fatal: the next report carries 24 h of history, so gaps fill in.
            if self.last_report_error is None:
                _LOGGER.warning("Report to PoolFlex failed: %s", e)
            self.last_report_error = str(e)
            return
        self.last_report_ok = time.time()
        self.last_report_error = None
