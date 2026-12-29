"""Building of Globalping requests and evaluation of their results."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import re
from statistics import fmean
from typing import Any

from .const import (
    CONF_COUNTRY,
    CONF_EXPECTED,
    CONF_INTERVAL,
    CONF_METHOD,
    CONF_PATH,
    CONF_PORT,
    CONF_PROBES,
    CONF_PROTOCOL,
    CONF_TARGET,
    EXPECT_NO_REPLY,
    PROTOCOLS,
    SUBENTRY_HTTP,
)

# Longest text from a response that is stored in a state attribute.
MAX_TEXT = 255

# Probes refuse to test private addresses. It is reported as a failure of the
# target, but it only means that the DNS server of the probe returned an address
# from its local network, so the target has not been tested at all.
_PRIVATE_ADDRESS_ERROR = "private ip ranges are not allowed"

# Paths that Globalping allows without a token.
_PUBLIC_PATHS = (
    re.compile(r"/"),
    re.compile(r"/robots\.txt"),
    re.compile(r"/favicon\.ico"),
    re.compile(r"/\.well-known/.*"),
    re.compile(r"(?:/[A-Za-z0-9_-]+)*/globalping-[A-Za-z0-9._-]+"),
)


def path_requires_token(path: str) -> bool:
    """Return True if Globalping refuses the path without a token."""
    if "?" in path or ".." in path:
        return True
    return not any(pattern.fullmatch(path) for pattern in _PUBLIC_PATHS)


def tests_per_hour(data: Mapping[str, Any]) -> float:
    """Return how much of the hourly limit a test uses up."""
    return data[CONF_PROBES] * 60 / data[CONF_INTERVAL]


def build_request(test_type: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Build the body of a request that creates a measurement."""
    request: dict[str, Any] = {
        "type": test_type,
        "target": data[CONF_TARGET],
        "locations": [{"country": data[CONF_COUNTRY], "limit": data[CONF_PROBES]}],
    }
    if test_type == SUBENTRY_HTTP:
        http_request = {"method": data[CONF_METHOD]}
        if path := data.get(CONF_PATH):
            http_request["path"], _, query = path.partition("?")
            if query:
                http_request["query"] = query
        options: dict[str, Any] = {
            "protocol": PROTOCOLS[data[CONF_PROTOCOL]],
            "request": http_request,
        }
        if port := data.get(CONF_PORT):
            options["port"] = port
        request["measurementOptions"] = options
    return request


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Result of a single probe.

    replied is None if the test did not run properly, so it says nothing about
    the target.
    """

    replied: bool | None
    country: str | None = None
    city: str | None = None
    network: str | None = None
    status_code: int | None = None
    status_text: str | None = None
    location: str | None = None
    server: str | None = None
    content_type: str | None = None
    ip_address: str | None = None
    time: float | None = None
    time_min: float | None = None
    time_max: float | None = None
    packet_loss: float | None = None
    certificate_expires: datetime | None = None
    certificate_trusted: bool | None = None
    error: str | None = None

    def as_attribute(self) -> dict[str, Any]:
        """Return the values useful in a state attribute."""
        values = {
            "country": self.country,
            "city": self.city,
            "network": self.network,
            "replied": self.replied,
            **self.response_details(),
            "status_code": self.status_code,
            "time": self.time,
            "packet_loss": self.packet_loss,
        }
        return {key: value for key, value in values.items() if value is not None}

    def response_details(self) -> dict[str, Any]:
        """Return details of the response, or the reason why there is none."""
        values = {
            "status_text": self.status_text,
            "location": self.location,
            "server": self.server,
            "content_type": self.content_type,
            "ip_address": self.ip_address,
            "error": self.error,
        }
        return {key: value for key, value in values.items() if value is not None}


def _parse_probe(test_type: str, item: dict[str, Any]) -> ProbeResult:
    """Parse the result of a single probe."""
    probe = item.get("probe") or {}
    result = item.get("result") or {}
    status = result.get("status")
    common = {key: probe.get(key) for key in ("country", "city", "network")}
    common["ip_address"] = result.get("resolvedAddress")

    # A page that is too slow or breaks in the middle fails too, but the server
    # has replied by then. That matters when no reply is expected.
    code = result.get("statusCode") if test_type == SUBENTRY_HTTP else None

    if (
        code is None
        and status == "failed"
        and result.get("failureSource", "target") == "target"
        and _PRIVATE_ADDRESS_ERROR not in str(result.get("rawOutput")).lower()
    ):
        return ProbeResult(
            replied=False,
            packet_loss=None if test_type == SUBENTRY_HTTP else 100,
            error=_error(result),
            **common,
        )
    if code is None and status != "finished":
        # Failure of the probe, its DNS server or of Globalping itself.
        return ProbeResult(replied=None, error=_error(result), **common)

    if test_type == SUBENTRY_HTTP:
        tls = result.get("tls") or {}
        expires = tls.get("expiresAt")
        time = (result.get("timings") or {}).get("total")
        headers = result.get("headers") or {}
        error = None if tls.get("authorized", True) else tls.get("error")
        if status == "failed":
            error = _error(result)
        return ProbeResult(
            replied=code is not None,
            status_code=code,
            status_text=result.get("statusCodeName"),
            location=_header(headers, "location"),
            server=_header(headers, "server"),
            content_type=_header(headers, "content-type"),
            time=time,
            time_min=time,
            time_max=time,
            certificate_expires=datetime.fromisoformat(expires) if expires else None,
            certificate_trusted=tls.get("authorized"),
            error=error,
            **common,
        )

    stats = result.get("stats") or {}
    return ProbeResult(
        replied=bool(stats.get("rcv")),
        time=stats.get("avg"),
        time_min=stats.get("min"),
        time_max=stats.get("max"),
        packet_loss=stats.get("loss"),
        **common,
    )


def _matches(code: int | None, expected: str) -> bool:
    """Compare a status code with an expected one, where x is any digit."""
    text = str(code)
    return len(text) == len(expected) and all(
        wanted in ("x", digit) for digit, wanted in zip(text, expected, strict=True)
    )


def _header(headers: Mapping[str, Any], name: str) -> str | None:
    """Return a response header, its value may be a list."""
    for key, value in headers.items():
        if key.lower() == name:
            text = ", ".join(value) if isinstance(value, list) else str(value)
            return text[:MAX_TEXT] or None
    return None


def _error(result: dict[str, Any]) -> str:
    """Return a short description of a failure."""
    output = " ".join(str(result.get("rawOutput") or "").split())
    return output[:MAX_TEXT] or str(result.get("status"))


@dataclass(frozen=True, slots=True)
class Measurement:
    """Results of all probes of one measurement."""

    id: str
    finished: datetime
    probes: tuple[ProbeResult, ...]

    @classmethod
    def from_api(
        cls, test_type: str, body: dict[str, Any], finished: datetime
    ) -> Measurement:
        """Create the measurement from an API response."""
        return cls(
            id=body["id"],
            finished=finished,
            probes=tuple(
                _parse_probe(test_type, item) for item in body.get("results") or []
            ),
        )

    @property
    def valid(self) -> list[ProbeResult]:
        """Return probes whose test says something about the target."""
        return [probe for probe in self.probes if probe.replied is not None]

    @property
    def first_error(self) -> str:
        """Return the reason why a probe failed."""
        return next((probe.error for probe in self.probes if probe.error), "-")

    @property
    def available(self) -> bool:
        """Return True unless most of the probes got no reply."""
        valid = self.valid
        return sum(not probe.replied for probe in valid) * 2 <= len(valid)

    def _is_unexpected(self, probe: ProbeResult, expected: list[str]) -> bool:
        """Return True if the probe got a reply that it should not have got."""
        return bool(
            probe.replied
            and expected
            and not any(_matches(probe.status_code, value) for value in expected)
        )

    def is_problem(self, expected: list[str]) -> bool:
        """Compare the results with the expectation.

        A single unexpected reply is a problem. Missing replies are a problem
        only if they prevail, so one broken probe does not raise an alarm.
        """
        if any(self._is_unexpected(probe, expected) for probe in self.valid):
            return True
        return not self.available and EXPECT_NO_REPLY not in expected

    def representative(self, expected: list[str]) -> ProbeResult | None:
        """Return the probe whose reply explains the state of the test best.

        Unexpected replies go first, then missing replies if they prevail, and
        then the most common reply.
        """
        replied = [probe for probe in self.valid if probe.replied]
        relevant = [p for p in replied if self._is_unexpected(p, expected)]
        if not relevant:
            missing = [probe for probe in self.valid if not probe.replied]
            relevant = replied if self.available else missing
        if not relevant:
            return None
        code = Counter(p.status_code for p in relevant).most_common(1)[0][0]
        return next(probe for probe in relevant if probe.status_code == code)

    def response_code(self, expected: list[str]) -> int | str | None:
        """Return the status code, or a special value if there was no reply."""
        probe = self.representative(expected)
        if probe is None:
            return None
        return probe.status_code if probe.replied else EXPECT_NO_REPLY

    @property
    def average_time(self) -> float | None:
        """Return the average response time in milliseconds."""
        times = [p.time for p in self.valid if p.replied and p.time is not None]
        return round(fmean(times), 1) if times else None

    @property
    def time_range(self) -> dict[str, float]:
        """Return the shortest and the longest response time in milliseconds."""
        replied = [p for p in self.valid if p.replied]
        shortest = [p.time_min for p in replied if p.time_min is not None]
        longest = [p.time_max for p in replied if p.time_max is not None]
        if not shortest or not longest:
            return {}
        return {"min": round(min(shortest), 1), "max": round(max(longest), 1)}

    @property
    def packet_loss(self) -> float | None:
        """Return the average packet loss in percent."""
        losses = [p.packet_loss for p in self.valid if p.packet_loss is not None]
        return round(fmean(losses), 1) if losses else None

    @property
    def certificate(self) -> ProbeResult | None:
        """Return the probe that saw the certificate expiring first."""
        seen = [p for p in self.valid if p.certificate_expires is not None]
        return min(seen, key=lambda p: p.certificate_expires) if seen else None


def expected_values(data: Mapping[str, Any]) -> list[str]:
    """Return the expectation as a list; an empty list means any reply."""
    expected = data.get(CONF_EXPECTED, [])
    if isinstance(expected, str):  # ping
        return [EXPECT_NO_REPLY] if expected == EXPECT_NO_REPLY else []
    return list(expected)
