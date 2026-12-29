"""API client for Globalping."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import API_BASE_URL, USER_AGENT

REQUEST_TIMEOUT = ClientTimeout(total=30)
POLL_INTERVAL = 1.0
# A single test may take up to 30 s on the probe, plus time to finalize it.
MEASUREMENT_TIMEOUT = 60
# The test is paid for from the limit by then, so do not give up too early.
MAX_POLL_ERRORS = 5


class GlobalpingError(Exception):
    """Base exception for Globalping API errors."""

    translation_key = "api_error"


class GlobalpingConnectionError(GlobalpingError):
    """The API could not be reached or returned garbage."""

    translation_key = "cannot_connect"


class GlobalpingAuthError(GlobalpingError):
    """The API token was rejected."""

    translation_key = "invalid_auth"


class GlobalpingTokenRequiredError(GlobalpingError):
    """The request uses an option that anonymous users may not use."""

    translation_key = "token_required"


class GlobalpingNoProbesError(GlobalpingError):
    """There is no probe online in the requested location."""

    translation_key = "no_probes"


class GlobalpingRateLimitError(GlobalpingError):
    """The hourly limit was used up."""

    translation_key = "rate_limit"

    def __init__(self, message: str, reset: int) -> None:
        """Initialize the error with the number of seconds until the reset."""
        super().__init__(message)
        self.reset = reset


@dataclass(frozen=True, slots=True)
class Limits:
    """Rate limit of the account or of the public IP address."""

    limit: int
    remaining: int
    reset: int
    credits: int | None = None


@dataclass(frozen=True, slots=True)
class CreatedMeasurement:
    """A measurement that was accepted by the API."""

    id: str
    limits: Limits | None


def _header_int(headers: Mapping[str, str], name: str) -> int | None:
    """Return an integer header or None."""
    try:
        return int(headers[name])
    except (KeyError, ValueError):
        return None


def _limits_from_headers(headers: Mapping[str, str]) -> Limits | None:
    """Read the rate limit from response headers."""
    limit = _header_int(headers, "X-RateLimit-Limit")
    remaining = _header_int(headers, "X-RateLimit-Remaining")
    reset = _header_int(headers, "X-RateLimit-Reset")
    if limit is None or remaining is None or reset is None:
        return None
    return Limits(limit, remaining, reset, _header_int(headers, "X-Credits-Remaining"))


class GlobalpingClient:
    """Small async client for the Globalping API."""

    def __init__(self, session: ClientSession, token: str | None = None) -> None:
        """Initialize the client."""
        self._session = session
        self._token = token

    async def _request(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> tuple[Any, Mapping[str, str]]:
        """Send a request and return the decoded body and the headers."""
        headers = {"User-Agent": USER_AGENT}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        try:
            async with self._session.request(
                method,
                f"{API_BASE_URL}{path}",
                headers=headers,
                json=json,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                status = response.status
                response_headers = response.headers
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
        except (ClientError, TimeoutError) as err:
            raise GlobalpingConnectionError(
                f"Request failed: {err or type(err).__name__}"
            ) from err

        if status < HTTPStatus.BAD_REQUEST:
            if body is None:
                raise GlobalpingConnectionError("The API returned an invalid response")
            return body, response_headers

        self._raise_for_error(status, body, response_headers)
        raise AssertionError  # not reachable

    def _raise_for_error(
        self, status: int, body: Any, headers: Mapping[str, str]
    ) -> None:
        """Translate an error response to an exception."""
        error = body.get("error") if isinstance(body, dict) else None
        if not isinstance(error, dict):
            error = {}
        message = str(error.get("message") or f"HTTP {status}")
        if isinstance(params := error.get("params"), dict) and params:
            message = f"{message} {'; '.join(str(value) for value in params.values())}"

        if status == HTTPStatus.UNAUTHORIZED:
            if error.get("type") == "authentication_required" or not self._token:
                raise GlobalpingTokenRequiredError(message)
            raise GlobalpingAuthError(message)
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            reset = _header_int(headers, "X-RateLimit-Reset")
            if reset is None:
                reset = _header_int(headers, "Retry-After")
            raise GlobalpingRateLimitError(message, 60 if reset is None else reset)
        if status == HTTPStatus.UNPROCESSABLE_ENTITY:
            raise GlobalpingNoProbesError(message)
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise GlobalpingConnectionError(message)
        raise GlobalpingError(message)

    async def async_get_limits(self) -> Limits:
        """Return the current rate limit. This request is free of charge."""
        body, _ = await self._request("GET", "/limits")
        try:
            create = body["rateLimit"]["measurements"]["create"]
            return Limits(
                limit=create["limit"],
                remaining=create["remaining"],
                reset=create["reset"],
                credits=(body.get("credits") or {}).get("remaining"),
            )
        except (KeyError, TypeError, AttributeError) as err:
            raise GlobalpingConnectionError(
                "The API returned an unexpected response"
            ) from err

    async def async_get_probe_counts(self) -> Counter[str]:
        """Return the number of online probes per country code."""
        body, _ = await self._request("GET", "/probes")
        try:
            return Counter(probe["location"]["country"] for probe in body)
        except (KeyError, TypeError) as err:
            raise GlobalpingConnectionError(
                "The API returned an unexpected response"
            ) from err

    async def async_create_measurement(
        self, request: dict[str, Any]
    ) -> CreatedMeasurement:
        """Start a measurement."""
        body, headers = await self._request("POST", "/measurements", request)
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            raise GlobalpingConnectionError("The API returned an unexpected response")
        return CreatedMeasurement(body["id"], _limits_from_headers(headers))

    async def async_wait_for_measurement(self, measurement_id: str) -> dict[str, Any]:
        """Wait until the measurement is finished and return it."""
        errors = 0
        try:
            async with asyncio.timeout(MEASUREMENT_TIMEOUT):
                while True:
                    await asyncio.sleep(POLL_INTERVAL)
                    try:
                        body, _ = await self._request(
                            "GET", f"/measurements/{measurement_id}"
                        )
                    except GlobalpingRateLimitError as err:
                        # Reading results has its own short-term limit.
                        await asyncio.sleep(max(err.reset, 1))
                        continue
                    except GlobalpingConnectionError:
                        errors += 1
                        if errors >= MAX_POLL_ERRORS:
                            raise
                        continue
                    if not isinstance(body, dict):
                        raise GlobalpingConnectionError(
                            "The API returned an unexpected response"
                        )
                    if body.get("status") != "in-progress":
                        return body
        except TimeoutError as err:
            raise GlobalpingConnectionError(
                "The measurement did not finish in time"
            ) from err
