"""Shared entity classes for Globalping."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_PROTOCOL, DASHBOARD_URL, DOMAIN, PROTOCOL_LABELS, SUBENTRY_HTTP
from .coordinator import GlobalpingConfigEntry, GlobalpingTestCoordinator


def hub_device_fields(entry: GlobalpingConfigEntry) -> dict[str, Any]:
    """Describe the device representing the Globalping service."""
    return {
        "identifiers": {(DOMAIN, entry.entry_id)},
        "name": "Globalping",
        "manufacturer": "Globalping",
        "entry_type": DeviceEntryType.SERVICE,
        "configuration_url": DASHBOARD_URL,
    }


def hub_device_info(entry: GlobalpingConfigEntry) -> DeviceInfo:
    """Return the device representing the Globalping service."""
    return DeviceInfo(**hub_device_fields(entry))


class GlobalpingTestEntity(CoordinatorEntity[GlobalpingTestCoordinator]):
    """Base entity of a configured test."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: GlobalpingTestCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        subentry = coordinator.subentry
        self._attr_unique_id = f"{subentry.subentry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            manufacturer="Globalping",
            model=(
                PROTOCOL_LABELS[subentry.data[CONF_PROTOCOL]]
                if subentry.subentry_type == SUBENTRY_HTTP
                else "Ping"
            ),
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Return True if the last test has been run properly."""
        return super().available and self.coordinator.data is not None
