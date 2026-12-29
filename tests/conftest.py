"""Fixtures for the Globalping tests."""

import re
from types import MappingProxyType

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_TOKEN
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.globalping import api
from custom_components.globalping.const import DOMAIN

API = "https://api.globalping.io/v1"


class FakeGlobalping:
    """Fake Globalping API."""

    def __init__(self, mock) -> None:
        self.requests = []
        self.headers = []
        self.results = []
        self.remaining = 250
        self.pending_polls = 1
        self.token_valid = True
        self.credits = None
        self.poll_errors = 0
        self.create_error = None  # (status, error, headers)
        self.countries = ["CZ", "US", "US", "DE"]
        mock.get(f"{API}/limits", side_effect=self.limits)
        mock.get(f"{API}/probes", side_effect=self.probes)
        mock.post(f"{API}/measurements", side_effect=self.create)
        mock.get(re.compile(f"{API}/measurements/.+"), side_effect=self.measurement)

    def _response(self, method, url, status=200, json=None, headers=None):
        return AiohttpClientMockResponse(
            method, url, status=status, json=json, headers=headers or {}
        )

    async def limits(self, method, url, data):
        if not self.token_valid:
            return self._response(
                method, url, 401, {"error": {"type": "unauthorized", "message": "No"}}
            )
        create = {"type": "ip", "limit": 250, "remaining": self.remaining, "reset": 600}
        body = {"rateLimit": {"measurements": {"create": create}}}
        if self.credits is not None:
            body["credits"] = {"remaining": self.credits}
        return self._response(method, url, json=body)

    async def probes(self, method, url, data):
        return self._response(
            method, url, json=[{"location": {"country": c}} for c in self.countries]
        )

    async def create(self, method, url, data):
        self.requests.append(data)
        if self.create_error:
            status, error, headers = self.create_error
            return self._response(method, url, status, {"error": error}, headers)
        self.remaining -= data["locations"][0]["limit"]
        self._polls = self.pending_polls
        headers = {
            "X-RateLimit-Limit": "250",
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": "500",
        }
        body = {"id": f"id{len(self.requests)}", "probesCount": 1}
        return self._response(method, url, 202, body, headers)

    async def measurement(self, method, url, data):
        if self.poll_errors:
            self.poll_errors -= 1
            return self._response(method, url, 502)
        if self._polls:
            self._polls -= 1
            return self._response(
                method, url, json={"id": "x", "status": "in-progress", "results": []}
            )
        return self._response(
            method,
            url,
            json={
                "id": str(url).rsplit("/", 1)[1],
                "status": "finished",
                "results": self.results,
            },
        )


def http_result(code=200, total=100, expires=None, **result):
    """Return a finished HTTP result."""
    tls = {"authorized": True, "expiresAt": expires} if expires else None
    return _item(
        status="finished", statusCode=code, timings={"total": total}, tls=tls, **result
    )


def ping_result(avg=10.0, loss=0):
    """Return a finished ping result."""
    rcv = 0 if loss == 100 else 3
    stats = {"min": avg, "avg": avg, "max": avg, "total": 3, "rcv": rcv, "loss": loss}
    return _item(status="finished", stats=stats)


def failed(source="target"):
    """Return a failed result."""
    return _item(status="failed", failureSource=source, rawOutput="socket hang up")


def cut_off(code):
    """Return a failure in the middle of the response."""
    return _item(
        status="failed",
        failureSource="target",
        rawOutput="Request timeout.",
        statusCode=code,
        timings={"total": 10000},
        tls=None,
    )


def _item(**result):
    return {"probe": {"country": "US", "city": "X", "network": "N"}, "result": result}


HTTP_DATA = {
    "target": "ha.example.com",
    "country": "US",
    "protocol": "https",
    "method": "HEAD",
    "expected": ["200"],
    "probes": 3,
    "interval": 15,
}
PING_DATA = {
    "target": "ha.example.com",
    "country": "US",
    "expected": "reply",
    "probes": 1,
    "interval": 15,
}


def make_entry(*subentries, token=None):
    """Return a config entry with (type, title, data) tests."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Globalping",
        data={CONF_TOKEN: token} if token else {},
        subentries_data=[
            ConfigSubentry(
                data=MappingProxyType(data),
                subentry_type=kind,
                title=title,
                unique_id=None,
            ).as_dict()
            for kind, title, data in subentries
        ],
    )


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations, monkeypatch):
    """Enable the integration and do not wait between polls."""
    monkeypatch.setattr(api, "POLL_INTERVAL", 0)


@pytest.fixture
def server(aioclient_mock):
    """Return the fake API."""
    return FakeGlobalping(aioclient_mock)
