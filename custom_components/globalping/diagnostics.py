"""Diagnostics for Globalping."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant

from .const import CONF_PATH, CONF_TARGET
from .coordinator import GlobalpingConfigEntry
from .model import Measurement

TO_REDACT = {
    CONF_TOKEN,
    CONF_TARGET,
    CONF_PATH,
    "error",
    "id",
    "location",
    "ip_address",
}


def _redacted_result(measurement: Measurement | None) -> dict[str, Any] | None:
    """Return the measurement without private data."""
    if measurement is None:
        return None
    # Redaction goes through lists, but not through tuples.
    result = asdict(measurement)
    return async_redact_data(result | {"probes": list(result["probes"])}, TO_REDACT)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GlobalpingConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return {
        "has_token": bool(entry.data.get(CONF_TOKEN)),
        "limits": asdict(entry.runtime_data.limits.data),
        "tests": [
            {
                "type": coordinator.test_type,
                "config": async_redact_data(dict(coordinator.subentry.data), TO_REDACT),
                "last_update_success": coordinator.last_update_success,
                "error_type": type(coordinator.last_exception).__name__,
                "result": _redacted_result(coordinator.data),
            }
            for coordinator in entry.runtime_data.tests.values()
        ],
    }
