"""Whether the last report to PoolFlex went through (only while reporting is on)."""

from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PoolFlexConfigEntry
from .const import CONF_TOKEN
from .entity import PoolFlexEntity


async def async_setup_entry(hass: HomeAssistant, entry: PoolFlexConfigEntry, add: AddEntitiesCallback) -> None:
    if entry.data.get(CONF_TOKEN):
        add([ReportingSensor(entry.runtime_data, "reporting")])


class ReportingSensor(PoolFlexEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        c = self.coordinator
        return c.last_report_ok is not None and c.last_report_error is None and not c.entry.data.get("rejected")

    @property
    def extra_state_attributes(self) -> dict:
        c = self.coordinator
        return {
            "unit_id": c.entry.data.get("unit_id"),
            "last_report": datetime.fromtimestamp(c.last_report_ok, timezone.utc).isoformat() if c.last_report_ok else None,
            "last_error": c.last_report_error,
        }
