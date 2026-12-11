"""Run status and minutes run for the current or most recent scheduled window."""

from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PoolFlexConfigEntry
from .entity import PoolFlexEntity

STATUSES = ["waiting", "running", "complete", "partial", "none", "learning"]


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


async def async_setup_entry(hass: HomeAssistant, entry: PoolFlexConfigEntry, add: AddEntitiesCallback) -> None:
    c = entry.runtime_data
    add([RunStatusSensor(c, "run_status"), RanSensor(c, "ran_minutes")])


class RunStatusSensor(PoolFlexEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    @property
    def native_value(self) -> str | None:
        run = (self.coordinator.data or {}).get("run")
        return run["status"] if run else None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        run = data.get("run") or {}
        makeup = data.get("makeup") or {}
        return {
            "pump_type": self.coordinator.pump_type,
            "window_date": run.get("window_date"),
            "window_start": _iso(run.get("start")),
            "window_end": _iso(run.get("end")),
            "scheduled_minutes": run.get("scheduled_min"),
            "last_result": run.get("last_result"),
            "running_threshold_kw": run.get("threshold_kw"),
            "steady_peak_kw": max((v for _, v in data.get("series", []) if v is not None), default=None),
            "last_makeup_decision": makeup.get("state"),
            "last_makeup_window": makeup.get("window_date"),
            "last_makeup_missing_minutes": makeup.get("missing_min"),
        }


class RanSensor(PoolFlexEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        run = (self.coordinator.data or {}).get("run")
        return run["ran_min"] if run else None
