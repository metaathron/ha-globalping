"""Coordinators for Globalping."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import timedelta
import logging
import random
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    GlobalpingAuthError,
    GlobalpingClient,
    GlobalpingError,
    GlobalpingRateLimitError,
    Limits,
)
from .const import CONF_EXPECTED, CONF_INTERVAL, DOMAIN
from .model import Measurement, build_request, expected_values

_LOGGER = logging.getLogger(__name__)

LIMITS_INTERVAL = timedelta(minutes=15)
MAX_PARALLEL_TESTS = 4


@dataclass
class GlobalpingData:
    """Runtime data of the config entry."""

    client: GlobalpingClient
    limits: GlobalpingLimitsCoordinator
    tests: dict[str, GlobalpingTestCoordinator]


type GlobalpingConfigEntry = ConfigEntry[GlobalpingData]


def _update_failed(err: GlobalpingError) -> UpdateFailed:
    """Convert an API error to an error with a translated message."""
    return UpdateFailed(
        str(err),
        translation_domain=DOMAIN,
        translation_key=err.translation_key,
        translation_placeholders={"error": str(err)},
    )


class GlobalpingLimitsCoordinator(DataUpdateCoordinator[Limits]):
    """Keep track of the hourly limit."""

    config_entry: GlobalpingConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GlobalpingConfigEntry,
        client: GlobalpingClient,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Globalping limits",
            update_interval=LIMITS_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> Limits:
        """Fetch the limits."""
        try:
            return await self.client.async_get_limits()
        except GlobalpingAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except GlobalpingError as err:
            raise _update_failed(err) from err

    @callback
    def async_limits_reported(self, limits: Limits) -> None:
        """Store limits that came along with a new measurement."""
        if limits.credits is None and self.data is not None:
            limits = replace(limits, credits=self.data.credits)
        # async_set_updated_data would postpone the regular update every time, so
        # credits, which seldom come along, would never be updated.
        self.data = limits
        self.last_update_success = True
        self.async_update_listeners()


class GlobalpingTestCoordinator(DataUpdateCoordinator[Measurement]):
    """Run one configured test periodically."""

    config_entry: GlobalpingConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GlobalpingConfigEntry,
        subentry: ConfigSubentry,
        client: GlobalpingClient,
        limits: GlobalpingLimitsCoordinator,
        semaphore: asyncio.Semaphore,
    ) -> None:
        """Initialize the coordinator."""
        self.client = client
        self.subentry = subentry
        self.test_type = subentry.subentry_type
        self.expected = expected_values(subentry.data)
        self._limits = limits
        self._semaphore = semaphore
        self._interval = timedelta(minutes=subentry.data[CONF_INTERVAL])
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"Globalping test {subentry.title}",
            update_interval=self._interval,
        )
        self._restore()

    # Every change of the configuration reloads the whole entry. Recent results
    # are kept in memory, so that it does not run all the tests again.

    @property
    def _cache(self) -> dict[str, tuple[dict[str, Any], Measurement]]:
        """Return the results that survive a reload of the entry."""
        return self.hass.data.setdefault(DOMAIN, {})

    @property
    def _cache_key(self) -> dict[str, Any]:
        """Return settings that affect the measurement itself."""
        return {
            key: value
            for key, value in self.subentry.data.items()
            if key not in (CONF_EXPECTED, CONF_INTERVAL)
        }

    @callback
    def _restore(self) -> None:
        """Use the result from before a reload if it is still fresh."""
        key, measurement = self._cache.get(self.subentry.subentry_id, (None, None))
        if measurement is None or key != self._cache_key:
            return
        remaining = measurement.finished + self._interval - dt_util.utcnow()
        if remaining > timedelta(0):
            self.data = measurement
            self.update_interval = remaining

    async def _async_update_data(self) -> Measurement:
        """Run the test."""
        self.update_interval = self._interval
        try:
            async with self._semaphore:
                created = await self.client.async_create_measurement(
                    build_request(self.test_type, self.subentry.data)
                )
                if created.limits:
                    self._limits.async_limits_reported(created.limits)
                body = await self.client.async_wait_for_measurement(created.id)
        except GlobalpingAuthError as err:
            raise ConfigEntryAuthFailed(
                str(err),
                translation_domain=DOMAIN,
                translation_key=err.translation_key,
                translation_placeholders={"error": str(err)},
            ) from err
        except GlobalpingRateLimitError as err:
            # Continue as soon as the limit is renewed, but not all at once.
            self.update_interval = timedelta(seconds=err.reset + random.randint(5, 60))
            raise _update_failed(err) from err
        except GlobalpingError as err:
            raise _update_failed(err) from err

        measurement = Measurement.from_api(self.test_type, body, dt_util.utcnow())
        if not measurement.valid:
            raise UpdateFailed(
                f"No probe was able to run the test: {measurement.first_error}",
                translation_domain=DOMAIN,
                translation_key="test_failed",
                translation_placeholders={"error": measurement.first_error},
            )
        self._cache[self.subentry.subentry_id] = (self._cache_key, measurement)
        return measurement
