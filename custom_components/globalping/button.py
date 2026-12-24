"""Button platform for Globalping."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import GlobalpingConfigEntry, GlobalpingTestCoordinator
from .entity import GlobalpingTestEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GlobalpingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up buttons of all tests."""
    for subentry_id, coordinator in entry.runtime_data.tests.items():
        async_add_entities(
            [GlobalpingRunTestButton(coordinator)], config_subentry_id=subentry_id
        )


class GlobalpingRunTestButton(GlobalpingTestEntity, ButtonEntity):
    """Runs the test immediately."""

    _attr_translation_key = "run_test"

    def __init__(self, coordinator: GlobalpingTestCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, "run_test")

    @property
    def available(self) -> bool:
        """Return True, the test can be retried even if the last one failed."""
        return True

    async def async_press(self) -> None:
        """Run the test and report why it failed, if it did."""
        await self.coordinator.async_refresh()
        if self.coordinator.last_update_success:
            return
        err = self.coordinator.last_exception
        if isinstance(err, HomeAssistantError):
            raise HomeAssistantError(
                *err.args,
                translation_domain=err.translation_domain,
                translation_key=err.translation_key,
                translation_placeholders=err.translation_placeholders,
            ) from err
        raise HomeAssistantError(str(err)) from err
