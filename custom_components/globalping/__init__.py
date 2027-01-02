"""The Globalping integration."""

from __future__ import annotations

import asyncio

from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.start import async_at_started

from .api import GlobalpingClient
from .const import DOMAIN, PLATFORMS
from .coordinator import (
    MAX_PARALLEL_TESTS,
    GlobalpingConfigEntry,
    GlobalpingData,
    GlobalpingLimitsCoordinator,
    GlobalpingTestCoordinator,
)
from .entity import hub_device_fields


async def async_setup_entry(hass: HomeAssistant, entry: GlobalpingConfigEntry) -> bool:
    """Set up Globalping from a config entry."""
    client = GlobalpingClient(async_get_clientsession(hass), entry.data.get(CONF_TOKEN))
    limits = GlobalpingLimitsCoordinator(hass, entry, client)
    await limits.async_config_entry_first_refresh()

    semaphore = asyncio.Semaphore(MAX_PARALLEL_TESTS)
    tests = {
        subentry_id: GlobalpingTestCoordinator(
            hass, entry, subentry, client, limits, semaphore
        )
        for subentry_id, subentry in entry.subentries.items()
    }
    entry.runtime_data = GlobalpingData(client, limits, tests)

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **hub_device_fields(entry)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def _async_first_run(hass: HomeAssistant) -> None:
        """Run the tests that have no result yet."""
        # A test takes several seconds, so do not block the setup by it.
        for coordinator in tests.values():
            if coordinator.data is None:
                entry.async_create_background_task(
                    hass, coordinator.async_refresh(), f"{coordinator.name} first run"
                )

    # Do not add to the load while Home Assistant is starting.
    entry.async_on_unload(async_at_started(hass, _async_first_run))

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: GlobalpingConfigEntry
) -> None:
    """Reload after a change of the token or of the tests."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GlobalpingConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GlobalpingConfigEntry) -> None:
    """Forget the cached results."""
    hass.data.pop(DOMAIN, None)
