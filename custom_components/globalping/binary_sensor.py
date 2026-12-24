"""Binary sensor platform for Globalping."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_COUNTRY, CONF_TARGET
from .coordinator import GlobalpingConfigEntry, GlobalpingTestCoordinator
from .entity import GlobalpingTestEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GlobalpingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors of all tests."""
    for subentry_id, coordinator in entry.runtime_data.tests.items():
        async_add_entities(
            [
                GlobalpingAvailabilitySensor(coordinator),
                GlobalpingProblemSensor(coordinator),
            ],
            config_subentry_id=subentry_id,
        )


class GlobalpingAvailabilitySensor(GlobalpingTestEntity, BinarySensorEntity):
    """Tells whether the target replies."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "availability"
    _unrecorded_attributes = frozenset({"probes"})

    def __init__(self, coordinator: GlobalpingTestCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, "availability")

    @property
    def is_on(self) -> bool:
        """Return True if the target replies."""
        return self.coordinator.data.available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the target and results of individual probes."""
        data = self.coordinator.subentry.data
        attributes: dict[str, Any] = {
            "target": data[CONF_TARGET],
            "country": data[CONF_COUNTRY],
        }
        if self.coordinator.data is not None:
            attributes["probes"] = [
                probe.as_attribute() for probe in self.coordinator.data.probes
            ]
        return attributes


class GlobalpingProblemSensor(GlobalpingTestEntity, BinarySensorEntity):
    """Tells whether the result differs from the expected one."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: GlobalpingTestCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, "problem")

    @property
    def is_on(self) -> bool:
        """Return True if the result is not the expected one."""
        return self.coordinator.data.is_problem(self.coordinator.expected)
