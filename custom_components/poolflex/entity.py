"""Shared base for PoolFlex entities: one device per pump."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, VERSION
from .coordinator import PoolFlexCoordinator


class PoolFlexEntity(CoordinatorEntity[PoolFlexCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: PoolFlexCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title, manufacturer="PoolFlex",
            model="Pool pump (observe only)", sw_version=VERSION,
        )
