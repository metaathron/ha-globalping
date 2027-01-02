"""Tests of the entities and of the scheduling."""

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from .conftest import HTTP_DATA, PING_DATA, failed, http_result, make_entry, ping_result


async def setup(hass, *subentries, token=None):
    """Set up an entry and wait for the first tests."""
    entry = make_entry(*subentries, token=token)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def later(hass, freezer, seconds):
    """Move the time."""
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


def value(hass, entity_id):
    """Return a state."""
    return hass.states.get(entity_id).state


async def test_http_entities(hass, server):
    """Test entities of an HTTP test."""
    server.results = [
        http_result(total=t, expires="2027-02-01T00:00:00.000Z") for t in (100, 300)
    ]
    entry = await setup(hass, ("http", "Web", HTTP_DATA))

    assert value(hass, "binary_sensor.web_availability") == "on"
    assert value(hass, "binary_sensor.web_problem") == "off"
    assert value(hass, "sensor.web_response_code") == "200"
    assert value(hass, "sensor.web_response_time") == "200.0"
    attributes = hass.states.get("sensor.web_response_time").attributes
    assert (attributes["min"], attributes["max"]) == (100, 300)
    assert (
        value(hass, "sensor.web_certificate_expiration") == "2027-02-01T00:00:00+00:00"
    )
    assert (
        hass.states.get("sensor.web_last_test").attributes["result_url"]
        == "https://globalping.io?measurement=id1"
    )
    assert value(hass, "sensor.globalping_remaining_tests") == "247"
    probes = hass.states.get("binary_sensor.web_availability").attributes["probes"]
    assert probes[0]["status_code"] == 200

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert {device.name for device in devices} == {"Globalping", "Web"}


async def test_http_without_tls(hass, server):
    """Test that plain HTTP has no certificate."""
    server.results = [http_result(301)]
    await setup(
        hass, ("http", "Web", HTTP_DATA | {"protocol": "http", "expected": ["301"]})
    )
    assert value(hass, "binary_sensor.web_problem") == "off"
    assert hass.states.get("sensor.web_certificate_expiration") is None


async def test_ping_entities(hass, server):
    """Test entities of a ping test."""
    server.results = [ping_result(12.34)]
    await setup(hass, ("ping", "Router", PING_DATA))
    assert value(hass, "binary_sensor.router_availability") == "on"
    assert value(hass, "sensor.router_ping_time") == "12.3"
    attributes = hass.states.get("sensor.router_ping_time").attributes
    assert (attributes["min"], attributes["max"]) == (12.3, 12.3)
    assert value(hass, "sensor.router_packet_loss") == "0.0"


async def test_periodic_run_and_outage(hass, server, freezer):
    """Test the interval and a transition to an outage."""
    server.results = [http_result()]
    await setup(hass, ("http", "Web", HTTP_DATA))
    server.results = [failed()]
    await later(hass, freezer, 14 * 60)
    assert len(server.requests) == 1
    await later(hass, freezer, 62)
    assert len(server.requests) == 2
    assert value(hass, "binary_sensor.web_availability") == "off"
    assert value(hass, "binary_sensor.web_problem") == "on"
    assert value(hass, "sensor.web_response_code") == "no_reply"
    code = hass.states.get("sensor.web_response_code")
    assert code.attributes["error"] == "socket hang up"


async def test_failed_test_is_not_an_outage(hass, server, freezer):
    """Test that entities are unavailable if the test itself fails."""
    server.results = [http_result()]
    await setup(hass, ("http", "Web", HTTP_DATA))
    server.results = [failed("internal")]
    await later(hass, freezer, 15 * 60 + 2)
    assert value(hass, "binary_sensor.web_availability") == "unavailable"
    assert value(hass, "binary_sensor.web_problem") == "unavailable"
    assert value(hass, "sensor.web_last_test") != "unavailable"


async def test_only_probe_in_own_network(hass, server):
    """Test that a private address is not reported as an outage."""
    server.results = [failed()]
    server.results[0]["result"]["rawOutput"] = "Private IP ranges are not allowed."
    await setup(hass, ("http", "Web", HTTP_DATA))
    assert value(hass, "binary_sensor.web_availability") == "unavailable"
    assert value(hass, "binary_sensor.web_problem") == "unavailable"


async def test_rate_limit(hass, server, freezer):
    """Test that testing continues once the limit is renewed."""
    server.create_error = (
        429,
        {"type": "rate_limit_exceeded", "message": "Too many"},
        {"X-RateLimit-Reset": "120"},
    )
    await setup(hass, ("http", "Web", HTTP_DATA))
    assert value(hass, "binary_sensor.web_availability") == "unavailable"
    server.create_error = None
    server.results = [http_result()]
    await later(hass, freezer, 119)
    assert len(server.requests) == 1
    await later(hass, freezer, 70)
    assert len(server.requests) == 2
    assert value(hass, "binary_sensor.web_availability") == "on"
    # and the usual interval applies again
    await later(hass, freezer, 14 * 60)
    assert len(server.requests) == 2
    await later(hass, freezer, 62)
    assert len(server.requests) == 3


async def test_first_run_waits_for_the_start(hass, server):
    """The first tests do not add to the load during the start."""
    hass.set_state(CoreState.starting)
    server.results = [http_result(200)]
    await setup(hass, ("http", "Web", HTTP_DATA))
    assert server.requests == []
    assert value(hass, "sensor.web_response_code") == "unavailable"
    assert value(hass, "binary_sensor.web_problem") == "unavailable"

    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(server.requests) == 1
    assert value(hass, "sensor.web_response_code") == "200"


async def test_unload_before_the_start(hass, server):
    """An entry unloaded during the start does not run its tests."""
    hass.set_state(CoreState.starting)
    entry = await setup(hass, ("http", "Web", HTTP_DATA))
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert server.requests == []


async def test_button(hass, server):
    """Test running a test on demand."""
    server.results = [http_result()]
    await setup(hass, ("http", "Web", HTTP_DATA))
    server.results = [http_result(500)]
    press = ("button", "press", {"entity_id": "button.web_run_test"})
    await hass.services.async_call(*press, blocking=True)
    assert value(hass, "sensor.web_response_code") == "500"

    server.create_error = (422, {"type": "no_probes_found", "message": "None"}, {})
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(*press, blocking=True)
    assert err.value.translation_key == "no_probes"
    assert value(hass, "button.web_run_test") != "unavailable"


async def test_reload_keeps_results(hass, server, freezer):
    """Test that a change of the configuration does not waste the limit."""
    server.results = [http_result()]
    entry = await setup(hass, ("http", "Web", HTTP_DATA), ("ping", "Ping", PING_DATA))
    assert len(server.requests) == 2
    await later(hass, freezer, 10 * 60)

    subentry = next(s for s in entry.subentries.values() if s.title == "Web")
    hass.config_entries.async_update_subentry(
        entry, subentry, data=HTTP_DATA | {"expected": ["403"]}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(server.requests) == 2
    assert value(hass, "binary_sensor.web_problem") == "on"

    # The original schedule is kept.
    await later(hass, freezer, 5 * 60 + 2)
    assert len(server.requests) == 4

    # A different target has to be tested immediately.
    hass.config_entries.async_update_subentry(
        entry,
        entry.subentries[subentry.subentry_id],
        data=HTTP_DATA | {"country": "CZ"},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(server.requests) == 5

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_invalid_token_starts_reauth(hass, server):
    """Test that a rejected token is reported."""
    server.token_valid = False
    entry = await setup(hass, token="bad")
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert hass.config_entries.flow.async_progress()[0]["context"]["source"] == "reauth"


async def test_diagnostics(hass, server, hass_client):
    """Test that diagnostics do not leak private data."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "diagnostics", {})
    server.results = [
        http_result(
            headers={"location": "https://ha.example.com/x"}, resolvedAddress="9.8.7.6"
        ),
        failed(),
    ]
    entry = await setup(hass, ("http", "Web", HTTP_DATA), token="secret-token")
    text = str(await get_diagnostics_for_config_entry(hass, hass_client, entry))
    assert "secret-token" not in text
    assert "ha.example.com" not in text
    assert "9.8.7.6" not in text
    assert "socket hang up" not in text


@pytest.mark.parametrize(("errors", "state"), [(4, "on"), (5, "unavailable")])
async def test_errors_while_waiting(hass, server, errors, state):
    """Test that a short outage of the API does not waste a running test."""
    server.results = [http_result()]
    server.poll_errors = errors
    await setup(hass, ("http", "Web", HTTP_DATA))
    assert len(server.requests) == 1
    assert value(hass, "binary_sensor.web_availability") == state


async def test_credits_are_updated_despite_frequent_tests(hass, server, freezer):
    """Test that limits reported by tests do not postpone the regular update."""
    server.credits = 100
    server.results = [http_result()]
    await setup(hass, ("http", "Web", HTTP_DATA | {"interval": 5}), token="ok")
    assert value(hass, "sensor.globalping_credits") == "100"
    server.credits = 150
    for _ in range(4):
        await later(hass, freezer, 5 * 60 + 2)
    assert len(server.requests) == 5
    assert value(hass, "sensor.globalping_credits") == "150"
    assert value(hass, "sensor.globalping_remaining_tests") == "235"
