"""PoolFlex for Home Assistant: watch a pool pump against its schedule and, only if the
owner opts in, report it to PoolFlex.

Phase 1 is observe-only: the pump's switch is never touched.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from . import api
from .const import CONF_TOKEN, DOMAIN, ISSUE_TOKEN_REJECTED
from .coordinator import PoolFlexCoordinator

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]

type PoolFlexConfigEntry = ConfigEntry[PoolFlexCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: PoolFlexConfigEntry) -> bool:
    coordinator = PoolFlexCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _reload(hass: HomeAssistant, entry: PoolFlexConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: PoolFlexConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Removing the pump is an opt-out: PoolFlex deletes its data within 30 days."""
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_TOKEN_REJECTED}_{entry.entry_id}")
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
    token = entry.data.get(CONF_TOKEN)
    if not token or entry.data.get("rejected"):
        return
    try:
        await api.withdraw(async_get_clientsession(hass), token, delete_now=False)
    except api.TokenRejected:
        pass
    except api.PoolFlexError as e:
        _LOGGER.warning(
            "Couldn't tell PoolFlex this pump was removed (%s). Reports have stopped; "
            "email hello@getpoolflex.com to have its data deleted.", e)
