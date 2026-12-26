"""Sensor platform for Globalping."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import Limits
from .const import CONF_PROTOCOL, RESULT_URL, SUBENTRY_HTTP, SUBENTRY_PING
from .coordinator import (
    GlobalpingConfigEntry,
    GlobalpingLimitsCoordinator,
    GlobalpingTestCoordinator,
)
from .entity import GlobalpingTestEntity, hub_device_info

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GlobalpingTestSensorDescription(SensorEntityDescription):
    """Describes a sensor of a test."""

    value_fn: Callable[[GlobalpingTestCoordinator], float | str | datetime | None]
    attributes_fn: Callable[[GlobalpingTestCoordinator], dict[str, Any]] | None = None


def _certificate_expires(coordinator: GlobalpingTestCoordinator) -> datetime | None:
    """Return the expiration of the certificate."""
    certificate = coordinator.data.certificate
    return certificate.certificate_expires if certificate else None


def _certificate_attributes(coordinator: GlobalpingTestCoordinator) -> dict[str, Any]:
    """Return whether the certificate is trusted."""
    certificate = coordinator.data.certificate
    return {"trusted": certificate.certificate_trusted} if certificate else {}


def _response_attributes(coordinator: GlobalpingTestCoordinator) -> dict[str, Any]:
    """Return details of the response shown in the state."""
    probe = coordinator.data.representative(coordinator.expected)
    return probe.response_details() if probe else {}


PING_SENSORS = (
    GlobalpingTestSensorDescription(
        key="ping_time",
        translation_key="ping_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda coordinator: coordinator.data.average_time,
        attributes_fn=lambda coordinator: coordinator.data.time_range,
    ),
    GlobalpingTestSensorDescription(
        key="packet_loss",
        translation_key="packet_loss",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda coordinator: coordinator.data.packet_loss,
    ),
)
HTTP_SENSORS = (
    GlobalpingTestSensorDescription(
        key="response_code",
        translation_key="response_code",
        value_fn=lambda coordinator: coordinator.data.response_code(
            coordinator.expected
        ),
        attributes_fn=_response_attributes,
    ),
    GlobalpingTestSensorDescription(
        key="response_time",
        translation_key="response_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda coordinator: coordinator.data.average_time,
        attributes_fn=lambda coordinator: coordinator.data.time_range,
    ),
)
CERTIFICATE_SENSOR = GlobalpingTestSensorDescription(
    key="certificate_expires",
    translation_key="certificate_expires",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=_certificate_expires,
    attributes_fn=_certificate_attributes,
)
LAST_TEST_SENSOR = GlobalpingTestSensorDescription(
    key="last_test",
    translation_key="last_test",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda coordinator: coordinator.data.finished,
    attributes_fn=lambda coordinator: {
        "result_url": f"{RESULT_URL}{coordinator.data.id}"
    },
)


@dataclass(frozen=True, kw_only=True)
class GlobalpingLimitSensorDescription(SensorEntityDescription):
    """Describes a sensor of the hub."""

    value_fn: Callable[[Limits], int | None]


REMAINING_TESTS_SENSOR = GlobalpingLimitSensorDescription(
    key="remaining_tests",
    translation_key="remaining_tests",
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda limits: limits.remaining,
)
CREDITS_SENSOR = GlobalpingLimitSensorDescription(
    key="credits",
    translation_key="credits",
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda limits: limits.credits,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GlobalpingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors of the hub and of all tests."""
    limits = entry.runtime_data.limits
    hub_sensors = [GlobalpingLimitSensor(limits, REMAINING_TESTS_SENSOR)]
    if limits.data.credits is not None:
        hub_sensors.append(GlobalpingLimitSensor(limits, CREDITS_SENSOR))
    async_add_entities(hub_sensors)

    for subentry_id, coordinator in entry.runtime_data.tests.items():
        descriptions = [LAST_TEST_SENSOR]
        if coordinator.test_type == SUBENTRY_PING:
            descriptions.extend(PING_SENSORS)
        elif coordinator.test_type == SUBENTRY_HTTP:
            descriptions.extend(HTTP_SENSORS)
            if coordinator.subentry.data[CONF_PROTOCOL] != "http":
                descriptions.append(CERTIFICATE_SENSOR)
        async_add_entities(
            [GlobalpingTestSensor(coordinator, desc) for desc in descriptions],
            config_subentry_id=subentry_id,
        )


class GlobalpingTestSensor(GlobalpingTestEntity, SensorEntity):
    """Sensor of a test."""

    entity_description: GlobalpingTestSensorDescription

    def __init__(
        self,
        coordinator: GlobalpingTestCoordinator,
        description: GlobalpingTestSensorDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Keep the time of the last successful test even after a failure."""
        if self.entity_description is LAST_TEST_SENSOR:
            return self.coordinator.data is not None
        return super().available

    @property
    def native_value(self) -> float | str | datetime | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional details."""
        attributes_fn = self.entity_description.attributes_fn
        if attributes_fn is None or self.coordinator.data is None:
            return None
        return attributes_fn(self.coordinator)


class GlobalpingLimitSensor(
    CoordinatorEntity[GlobalpingLimitsCoordinator], SensorEntity
):
    """Sensor of the hub."""

    _attr_has_entity_name = True
    entity_description: GlobalpingLimitSensorDescription

    def __init__(
        self,
        coordinator: GlobalpingLimitsCoordinator,
        description: GlobalpingLimitSensorDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._update_attributes()

    def _update_attributes(self) -> None:
        """Compute the attributes once per update, the reset time is relative."""
        limits = self.coordinator.data
        if self.entity_description is REMAINING_TESTS_SENSOR:
            self._attr_extra_state_attributes = {
                "limit": limits.limit,
                "resets_at": (
                    dt_util.utcnow().replace(microsecond=0)
                    + timedelta(seconds=limits.reset)
                ),
            }

    def _handle_coordinator_update(self) -> None:
        """Handle new limits."""
        self._update_attributes()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> int | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data)
