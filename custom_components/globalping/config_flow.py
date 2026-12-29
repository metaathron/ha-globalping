"""Config flow for Globalping."""

from __future__ import annotations

from collections.abc import Mapping
from ipaddress import ip_address
import re
from typing import Any

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    CountrySelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import GlobalpingAuthError, GlobalpingClient, GlobalpingError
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
    DEFAULT_INTERVAL,
    DEFAULT_PROBES,
    DOMAIN,
    EXPECT_NO_REPLY,
    EXPECT_REPLY,
    MAX_INTERVAL,
    MAX_PROBES,
    METHODS,
    PROTOCOL_LABELS,
    SECTION_ADVANCED,
    SUBENTRY_HTTP,
    SUBENTRY_PING,
    TOKENS_URL,
)
from .model import path_requires_token, tests_per_hour

_HOSTNAME = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+"
    r"(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})",
    re.IGNORECASE,
)
# An x stands for any digit, so 4xx is any error of the client.
_STATUS_CODE = re.compile(r"[1-5][0-9x]{2}")
_CODE_GROUPS = ("2xx", "3xx", "4xx", "5xx")
# Offered in the form with names from the translations; others can be typed.
# These are the final codes registered by IANA, 418 and those of Cloudflare.
# fmt: off
_KNOWN_CODES = (
    200, 201, 202, 203, 204, 205, 206, 207, 208, 226,
    300, 301, 302, 303, 304, 305, 307, 308,
    400, 401, 402, 403, 404, 405, 406, 407, 408, 409, 410, 411,
    412, 413, 414, 415, 416, 417, 418, 421, 422, 423, 424, 425,
    426, 428, 429, 431, 451,
    500, 501, 502, 503, 504, 505, 506, 507, 508, 510, 511, 520,
    521, 522, 523, 524, 525, 526, 530,
)
# fmt: on
# Every group goes before its codes.
_EXPECTED_HTTP = [
    EXPECT_NO_REPLY,
    *sorted(
        (*_CODE_GROUPS, *map(str, _KNOWN_CODES)),
        key=lambda code: (code[0], code not in _CODE_GROUPS, code),
    ),
]

TOKEN_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
        )
    }
)


class GlobalpingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Globalping."""

    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the types of tests."""
        return {SUBENTRY_PING: PingSubentryFlow, SUBENTRY_HTTP: HttpSubentryFlow}

    async def _async_validate(
        self, user_input: dict[str, Any], errors: dict[str, str]
    ) -> dict[str, str]:
        """Check the token and return data of the entry."""
        token = user_input.get(CONF_TOKEN, "").strip()
        client = GlobalpingClient(async_get_clientsession(self.hass), token or None)
        try:
            await client.async_get_limits()
        except GlobalpingAuthError:
            errors["base"] = "invalid_auth"
        except GlobalpingError:
            errors["base"] = "cannot_connect"
        return {CONF_TOKEN: token} if token else {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = await self._async_validate(user_input, errors)
            if not errors:
                return self.async_create_entry(title="Globalping", data=data)
        return self._show_token_form("user", errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add, change or remove the token."""
        return await self._async_update_token(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a rejected token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token."""
        return await self._async_update_token(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def _async_update_token(
        self, step_id: str, entry: ConfigEntry, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Replace the token of an existing entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = await self._async_validate(user_input, errors)
            if not errors:
                self.hass.config_entries.async_update_entry(entry, data=data)
                # The update listener takes care of loaded entries only.
                if not entry.update_listeners:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(
                    reason="reconfigure_successful"
                    if self.source == SOURCE_RECONFIGURE
                    else "reauth_successful"
                )
        return self._show_token_form(step_id, errors, entry.data)

    def _show_token_form(
        self,
        step_id: str,
        errors: dict[str, str],
        suggested: Mapping[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the form with the token."""
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(TOKEN_SCHEMA, suggested),
            errors=errors,
            description_placeholders={"tokens_url": TOKENS_URL},
        )


def _number(minimum: int, maximum: int, unit: str | None = None) -> NumberSelector:
    """Return a selector of an integer."""
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def validate_target(target: str) -> str | None:
    """Return a key of an error if the target cannot be tested."""
    try:
        address = ip_address(target.strip("[]"))
    except ValueError:
        return None if _HOSTNAME.fullmatch(target) else "invalid_target"
    return None if address.is_global else "private_target"


class GlobalpingSubentryFlow(ConfigSubentryFlow):
    """Common part of the flows that add and change a test."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a test."""
        return await self._async_step_test("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a test."""
        return await self._async_step_test("reconfigure", user_input)

    def _schema(self, current: Mapping[str, Any]) -> vol.Schema:
        """Return the form."""
        raise NotImplementedError

    def _process(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        """Validate and normalize settings specific for the type."""
        raise NotImplementedError

    def _default_title(self, data: dict[str, Any]) -> str:
        """Return a title for a test without a name."""
        raise NotImplementedError

    async def _async_step_test(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        """Show and process the form."""
        errors: dict[str, str] = {}
        reconfigure = self.source == SOURCE_RECONFIGURE
        current: dict[str, Any] = {}
        if reconfigure:
            subentry = self._get_reconfigure_subentry()
            current = {CONF_NAME: subentry.title, **subentry.data}

        if user_input is not None:
            data = dict(user_input)
            data.update(data.pop(SECTION_ADVANCED, {}))
            current = dict(data)
            name = data.pop(CONF_NAME, "").strip()
            data[CONF_TARGET] = data[CONF_TARGET].strip().rstrip(".")
            data[CONF_PROBES] = int(data[CONF_PROBES])
            data[CONF_INTERVAL] = int(data[CONF_INTERVAL])
            if error := validate_target(data[CONF_TARGET]):
                errors[CONF_TARGET] = error
            self._process(data, errors)
            if not errors and not await self._async_has_probes(data[CONF_COUNTRY]):
                errors[CONF_COUNTRY] = "no_probes"
            if not errors:
                title = name or self._default_title(data)
                if reconfigure:
                    return self.async_update_and_abort(
                        self._get_entry(), subentry, title=title, data=data
                    )
                return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id=step_id,
            data_schema=self._schema(current),
            errors=errors,
            description_placeholders=self._usage(),
        )

    async def _async_has_probes(self, country: str) -> bool:
        """Check that there are probes in the country."""
        client = GlobalpingClient(
            async_get_clientsession(self.hass), self._get_entry().data.get(CONF_TOKEN)
        )
        try:
            return (await client.async_get_probe_counts())[country] > 0
        except GlobalpingError:
            # Do not block the configuration by a temporary failure.
            return True

    def _usage(self) -> dict[str, str]:
        """Return the part of the hourly limit used by the other tests."""
        entry = self._get_entry()
        own_id = (
            self._reconfigure_subentry_id if self.source == SOURCE_RECONFIGURE else None
        )
        used = sum(
            tests_per_hour(subentry.data)
            for subentry in entry.subentries.values()
            if subentry.subentry_id != own_id
        )
        limits = getattr(getattr(entry, "runtime_data", None), "limits", None)
        limit = limits.data.limit if limits and limits.data else "?"
        return {"used": f"{used:.0f}", "limit": str(limit)}

    @staticmethod
    def _name_and_target(current: Mapping[str, Any]) -> dict[Any, Any]:
        """Return the fields at the top of the form."""
        return {
            vol.Optional(
                CONF_NAME, description={"suggested_value": current.get(CONF_NAME)}
            ): TextSelector(),
            vol.Required(
                CONF_TARGET, description={"suggested_value": current.get(CONF_TARGET)}
            ): TextSelector(),
        }

    @staticmethod
    def _country(current: Mapping[str, Any]) -> dict[Any, Any]:
        """Return the field with the country."""
        return {
            vol.Required(
                CONF_COUNTRY,
                description={"suggested_value": current.get(CONF_COUNTRY)},
            ): CountrySelector()
        }

    @staticmethod
    def _probes_and_interval(current: Mapping[str, Any]) -> dict[Any, Any]:
        """Return the fields that affect the usage of the limit."""
        return {
            vol.Required(
                CONF_PROBES, default=current.get(CONF_PROBES, DEFAULT_PROBES)
            ): _number(1, MAX_PROBES),
            vol.Required(
                CONF_INTERVAL, default=current.get(CONF_INTERVAL, DEFAULT_INTERVAL)
            ): _number(1, MAX_INTERVAL, "min"),
        }


class PingSubentryFlow(GlobalpingSubentryFlow):
    """Add or change a ping test."""

    def _schema(self, current: Mapping[str, Any]) -> vol.Schema:
        """Return the form."""
        return vol.Schema(
            {
                **self._name_and_target(current),
                **self._country(current),
                vol.Required(
                    CONF_EXPECTED, default=current.get(CONF_EXPECTED, EXPECT_REPLY)
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[EXPECT_REPLY, EXPECT_NO_REPLY],
                        translation_key="expected_ping",
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                **self._probes_and_interval(current),
            }
        )

    def _process(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        """Ping has no additional settings."""

    def _default_title(self, data: dict[str, Any]) -> str:
        """Return a title for a test without a name."""
        return f"{data[CONF_TARGET]} (Ping, {data[CONF_COUNTRY]})"


class HttpSubentryFlow(GlobalpingSubentryFlow):
    """Add or change an HTTP test."""

    def _schema(self, current: Mapping[str, Any]) -> vol.Schema:
        """Return the form."""
        return vol.Schema(
            {
                **self._name_and_target(current),
                vol.Required(
                    CONF_PROTOCOL, default=current.get(CONF_PROTOCOL, "https")
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(PROTOCOL_LABELS),
                        translation_key="protocol",
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                **self._country(current),
                vol.Optional(
                    CONF_EXPECTED,
                    description={"suggested_value": current.get(CONF_EXPECTED, [])},
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=_EXPECTED_HTTP,
                        translation_key="expected_http",
                        multiple=True,
                        custom_value=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                **self._probes_and_interval(current),
                vol.Required(SECTION_ADVANCED): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_PATH,
                                description={"suggested_value": current.get(CONF_PATH)},
                            ): TextSelector(),
                            vol.Optional(
                                CONF_PORT,
                                description={"suggested_value": current.get(CONF_PORT)},
                            ): _number(1, 65535),
                            vol.Required(
                                CONF_METHOD, default=current.get(CONF_METHOD, "HEAD")
                            ): SelectSelector(
                                SelectSelectorConfig(
                                    options=METHODS, mode=SelectSelectorMode.DROPDOWN
                                )
                            ),
                        }
                    ),
                    {
                        "collapsed": not (
                            current.get(CONF_PATH) or current.get(CONF_PORT)
                        )
                    },
                ),
            }
        )

    def _process(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        """Validate and normalize settings of HTTP."""
        expected: list[str] = []
        for value in data.get(CONF_EXPECTED, []):
            # Accept several codes typed at once, such as "301, 302".
            expected.extend(re.split(r"[\s,;]+", value.strip().lower()))
        data[CONF_EXPECTED] = list(dict.fromkeys(filter(None, expected)))
        if any(
            value != EXPECT_NO_REPLY and not _STATUS_CODE.fullmatch(value)
            for value in data[CONF_EXPECTED]
        ):
            errors[CONF_EXPECTED] = "invalid_code"

        if CONF_PORT in data:
            data[CONF_PORT] = int(data[CONF_PORT])

        # Errors cannot be assigned to a field in a section, so use the base.
        path = data.pop(CONF_PATH, "").strip()
        if not path:
            return
        data[CONF_PATH] = path = path if path.startswith("/") else f"/{path}"
        if path_requires_token(path) and not self._get_entry().data.get(CONF_TOKEN):
            errors["base"] = "path_requires_token"

    def _default_title(self, data: dict[str, Any]) -> str:
        """Return a title for a test without a name."""
        label = PROTOCOL_LABELS[data[CONF_PROTOCOL]]
        return f"{data[CONF_TARGET]} ({label}, {data[CONF_COUNTRY]})"
