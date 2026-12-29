"""Tests of the evaluation of results."""

from datetime import UTC, datetime

import pytest

from custom_components.globalping.config_flow import validate_target
from custom_components.globalping.model import (
    Measurement,
    build_request,
    expected_values,
    path_requires_token,
)

from .conftest import HTTP_DATA, PING_DATA, cut_off, failed, http_result, ping_result


def measure(kind, *results):
    """Parse results."""
    body = {"id": "x", "results": list(results)}
    return Measurement.from_api(kind, body, datetime.now(UTC))


@pytest.mark.parametrize(
    ("results", "expected", "available", "problem", "code"),
    [
        # Plain availability
        ([http_result(200)] * 3, ["200"], True, False, 200),
        ([http_result(200)] * 3, [], True, False, 200),
        ([http_result(301)] * 3, ["301"], True, False, 301),
        ([http_result(301)] * 3, ["200"], True, True, 301),
        ([http_result(200)] * 3, ["200", "301"], True, False, 200),
        # Groups of codes
        ([http_result(204)] * 3, ["2xx"], True, False, 204),
        ([http_result(418)] * 3, ["41x"], True, False, 418),
        ([http_result(404)] * 3, ["41x"], True, True, 404),
        ([http_result(403)] * 2 + [http_result(200)], ["4xx"], True, True, 200),
        ([http_result(502)] * 3, ["200", "5xx"], True, False, 502),
        ([failed()] * 3, ["4xx"], False, True, "no_reply"),
        # One broken probe is not an outage, most of them are
        ([http_result(200)] * 2 + [failed()], ["200"], True, False, 200),
        ([http_result(200)] + [failed()] * 2, ["200"], False, True, "no_reply"),
        ([failed()], ["200"], False, True, "no_reply"),
        ([failed()], [], False, True, "no_reply"),
        # Geoblocking by a status code: one leak is enough
        ([http_result(403)] * 3, ["403"], True, False, 403),
        ([http_result(403)] * 2 + [http_result(200)], ["403"], True, True, 200),
        # Geoblocking by closing the connection
        ([failed()] * 3, ["no_reply"], False, False, "no_reply"),
        ([failed()] * 2 + [http_result(200)], ["no_reply"], False, True, 200),
        ([failed(), http_result(403)], ["no_reply", "403"], True, False, 403),
        # A reply counts even if the rest of the page did not arrive
        ([cut_off(200)] * 3, ["200"], True, False, 200),
        ([cut_off(200)] * 3, ["no_reply"], True, True, 200),
        # Failures of the probe do not say anything about the target
        ([failed("internal"), http_result(200)], ["200"], True, False, 200),
        ([failed("resolver")] * 2 + [failed()], ["no_reply"], False, False, "no_reply"),
    ],
)
def test_http(results, expected, available, problem, code):
    """Test the evaluation of HTTP results."""
    measurement = measure("http", *results)
    assert measurement.available is available
    assert measurement.is_problem(expected) is problem
    assert measurement.response_code(expected) == code


@pytest.mark.parametrize(
    ("results", "expected", "available", "problem", "time", "loss"),
    [
        ([ping_result(10), ping_result(20)], "reply", True, False, 15, 0),
        ([ping_result(None, 100)], "reply", False, True, None, 100),
        ([ping_result(None, 100)], "no_reply", False, False, None, 100),
        ([ping_result(10)], "no_reply", True, True, 10, 0),
        ([ping_result(10, 50), failed()], "reply", True, False, 10, 75),
    ],
)
def test_ping(results, expected, available, problem, time, loss):
    """Test the evaluation of ping results."""
    measurement = measure("ping", *results)
    assert measurement.available is available
    assert measurement.is_problem(expected_values({"expected": expected})) is problem
    assert measurement.average_time == time
    assert measurement.packet_loss == loss


def test_time_range():
    """Test the shortest and the longest time of all probes."""
    http = [http_result(total=100), http_result(total=300), failed()]
    assert measure("http", *http).time_range == {"min": 100, "max": 300}

    ping = [ping_result(20), ping_result(30), ping_result(None, 100)]
    ping[0]["result"]["stats"] |= {"min": 11.26, "max": 45}
    assert measure("ping", *ping).time_range == {"min": 11.3, "max": 45}

    assert measure("http", failed()).time_range == {}
    assert measure("ping", ping_result(None, 100)).time_range == {}


def test_nothing_valid():
    """Test that failures of probes are not considered an outage."""
    assert not measure("http", failed("internal")).valid
    assert not measure("http").valid


@pytest.mark.parametrize("kind", ["http", "ping"])
def test_private_address(kind):
    """Test that a probe resolving the target to its own network is ignored."""
    private = failed()
    private["result"]["rawOutput"] = "Private IP ranges are not allowed."
    reply = http_result(200) if kind == "http" else ping_result(10)

    assert not measure(kind, private).valid
    assert measure(kind, private).first_error == "Private IP ranges are not allowed."
    for expected in ([], ["no_reply"]):
        measurement = measure(kind, private, private, reply)
        assert measurement.valid == measure(kind, reply).valid
        assert measurement.available
        assert measurement.is_problem(expected) is bool(expected)


def test_certificate():
    """Test that the certificate expiring first is used."""
    measurement = measure(
        "http",
        http_result(expires="2027-03-01T00:00:00.000Z"),
        http_result(expires="2027-02-01T00:00:00.000Z"),
    )
    expires = measurement.certificate.certificate_expires
    assert expires == datetime(2027, 2, 1, tzinfo=UTC)


def test_requests():
    """Test bodies of the requests."""
    location = {"country": "US", "limit": 3}
    assert build_request("http", HTTP_DATA) == {
        "type": "http",
        "target": "ha.example.com",
        "locations": [location],
        "measurementOptions": {"protocol": "HTTPS", "request": {"method": "HEAD"}},
    }
    custom = HTTP_DATA | {"path": "/a?b=1&c=2", "port": 8443, "protocol": "http2"}
    assert build_request("http", custom)["measurementOptions"] == {
        "protocol": "HTTP2",
        "port": 8443,
        "request": {"method": "HEAD", "path": "/a", "query": "b=1&c=2"},
    }
    assert build_request("ping", PING_DATA) == {
        "type": "ping",
        "target": "ha.example.com",
        "locations": [location | {"limit": 1}],
    }


@pytest.mark.parametrize(
    ("path", "required"),
    [
        ("/", False),
        ("/robots.txt", False),
        ("/.well-known/security.txt", False),
        ("/status/globalping-check.html", False),
        ("/robots.txt?x=1", True),
        ("/.well-known/../admin", True),
        ("/status", True),
    ],
)
def test_path_requires_token(path, required):
    """Test which paths are allowed without a token."""
    assert path_requires_token(path) is required


@pytest.mark.parametrize(
    ("target", "error"),
    [
        ("ha.example.com", None),
        ("xn--hkyrky-ptac70bc.cz", None),
        ("1.1.1.1", None),
        ("2606:4700:4700::1111", None),
        ("192.168.1.1", "private_target"),
        ("fd00::1", "private_target"),
        ("https://ha.example.com", "invalid_target"),
        ("ha.example.com/path", "invalid_target"),
        ("ha.example.com:8443", "invalid_target"),
        ("localhost", "invalid_target"),
        ("1.2.3.400", "invalid_target"),
        ("", "invalid_target"),
    ],
)
def test_validate_target(target, error):
    """Test the validation of addresses."""
    assert validate_target(target) == error


def test_response_details():
    """Test that details belong to the reply shown in the state."""
    redirect = http_result(
        301,
        statusCodeName="Moved Permanently",
        headers={"location": "https://example.com/", "server": ["a", "b"]},
        resolvedAddress="1.2.3.4",
    )
    measurement = measure("http", http_result(200), http_result(200), redirect)
    assert measurement.representative(["200"]).response_details() == {
        "status_text": "Moved Permanently",
        "location": "https://example.com/",
        "server": "a, b",
        "ip_address": "1.2.3.4",
    }
    assert measurement.representative([]).status_code == 200
    probe = measure("http", failed()).representative(["no_reply"])
    assert probe.response_details() == {"error": "socket hang up"}
