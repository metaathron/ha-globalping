"""Tests of the config flow."""

import json
from pathlib import Path

from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.globalping import config_flow
from custom_components.globalping.const import DOMAIN

from .conftest import HTTP_DATA, http_result, make_entry, ping_result


async def start(hass, entry, kind, **context):
    """Start a subentry flow."""
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, kind), context={"source": "user"} | context
    )


async def setup(hass, *subentries, token=None):
    """Set up an entry."""
    entry = make_entry(*subentries, token=token)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


HTTP_INPUT = {
    "target": "ha.example.com",
    "protocol": "http",
    "country": "US",
    "expected": ["301, 302", "no_reply"],
    "probes": 2.0,
    "interval": 60.0,
    "advanced": {"method": "HEAD"},
}


@pytest.mark.parametrize("token", [None, "abc"])
async def test_hub(hass, server, token):
    """Test adding the hub with and without a token."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    user_input = {"token": token} if token else {}
    if token:
        server.token_valid = False
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )
        assert result["errors"] == {"base": "invalid_auth"}
        server.token_valid = True
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == user_input
    await hass.async_block_till_done(wait_background_tasks=True)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["reason"] == "single_instance_allowed"


async def test_change_token(hass, server):
    """Test adding and removing the token later."""
    entry = await setup(hass)
    for user_input in ({"token": "new"}, {}):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.data == user_input


async def test_reauth(hass, server):
    """Test replacing a rejected token."""
    server.token_valid = False
    entry = await setup(hass, token="bad")
    flow = hass.config_entries.flow.async_progress()[0]
    server.token_valid = True
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"token": "ok"}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data == {"token": "ok"}
    assert entry.state.value == "loaded"


async def test_http(hass, server):
    """Test adding an HTTP test."""
    server.results = [http_result(301)]
    entry = await setup(hass)
    result = await start(hass, entry, "http")
    assert result["description_placeholders"] == {"used": "0", "limit": "250"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], HTTP_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "ha.example.com (HTTP, US)"
    assert result["data"] == {
        "target": "ha.example.com",
        "protocol": "http",
        "country": "US",
        "expected": ["301", "302", "no_reply"],
        "probes": 2,
        "interval": 60,
        "method": "HEAD",
    }
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (
        hass.states.get("binary_sensor.ha_example_com_http_us_problem").state == "off"
    )


async def test_ping(hass, server):
    """Test adding a ping test."""
    server.results = [ping_result()]
    entry = await setup(hass)
    result = await start(hass, entry, "ping")
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "Router",
            "target": "1.1.1.1",
            "country": "CZ",
            "expected": "reply",
            "probes": 1,
            "interval": 5,
        },
    )
    assert result["title"] == "Router"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.router_ping_time").state == "10.0"


@pytest.mark.parametrize(
    ("change", "errors"),
    [
        ({"target": "https://ha.example.com"}, {"target": "invalid_target"}),
        ({"target": "10.0.0.1"}, {"target": "private_target"}),
        ({"country": "AQ"}, {"country": "no_probes"}),
        ({"expected": ["xxx"]}, {"expected": "invalid_code"}),
        ({"expected": ["2x"]}, {"expected": "invalid_code"}),
        ({"expected": ["6xx"]}, {"expected": "invalid_code"}),
        (
            {"advanced": {"method": "GET", "path": "status"}},
            {"base": "path_requires_token"},
        ),
    ],
)
async def test_errors(hass, server, change, errors):
    """Test that invalid settings are refused and can be fixed."""
    entry = await setup(hass)
    result = await start(hass, entry, "http")
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], HTTP_INPUT | change
    )
    assert result["errors"] == errors
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], HTTP_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_with_path(hass, server):
    """Test changing a test, including a path that requires a token."""
    entry = await setup(hass, ("http", "Web", HTTP_DATA), token="abc")
    subentry_id = next(iter(entry.subentries))
    result = await start(
        hass, entry, "http", source="reconfigure", subentry_id=subentry_id
    )
    assert result["step_id"] == "reconfigure"
    advanced = {"method": "GET", "path": "status?a=1", "port": 8443.0}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], HTTP_INPUT | {"name": "New", "advanced": advanced}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry = entry.subentries[subentry_id]
    assert subentry.title == "New"
    assert subentry.data["path"] == "/status?a=1"
    assert subentry.data["port"] == 8443
    assert server.requests[-1]["measurementOptions"]["request"]["query"] == "a=1"


@pytest.mark.parametrize("language", ["en", "cs"])
async def test_offered_codes(hass, server, language):
    """Every offered code has a name, and every name is offered."""
    entry = await setup(hass)
    result = await start(hass, entry, "http")
    schema = result["data_schema"].schema
    options = schema["expected"].config["options"]
    assert options[:4] == ["no_reply", "2xx", "200", "201"]
    for group, first in (("3xx", "300"), ("4xx", "400"), ("5xx", "500")):
        assert options[options.index(group) + 1] == first
    assert {"200", "404", "418", "451", "503", "522"} <= set(options)

    path = Path(config_flow.__file__).parent / "translations" / f"{language}.json"
    names = json.loads(path.read_text("utf-8"))["selector"]["expected_http"]["options"]
    assert list(names) == options
    assert all(names[code].startswith(f"{code} ") for code in options[1:])


async def test_groups_of_codes(hass, server):
    """Groups can be chosen or typed, in any case and several at once."""
    server.results = [http_result(418)]
    entry = await setup(hass)
    result = await start(hass, entry, "http")
    await hass.config_entries.subentries.async_configure(
        result["flow_id"], HTTP_INPUT | {"expected": ["3xx", "41X, 5xx"]}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry = next(iter(entry.subentries.values()))
    assert subentry.data["expected"] == ["3xx", "41x", "5xx"]
    problem = next(
        state
        for state in hass.states.async_all("binary_sensor")
        if state.entity_id.endswith("_problem")
    )
    assert problem.state == "off"
