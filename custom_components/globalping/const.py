"""Constants for the Globalping integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "globalping"
PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

VERSION = "1.0.0"
API_BASE_URL = "https://api.globalping.io/v1"
DASHBOARD_URL = "https://dash.globalping.io"
TOKENS_URL = "https://dash.globalping.io/tokens"
RESULT_URL = "https://globalping.io?measurement="
USER_AGENT = f"ha-globalping/{VERSION} (https://github.com/metaathron/ha-globalping)"

SUBENTRY_PING = "ping"
SUBENTRY_HTTP = "http"

CONF_TARGET = "target"
CONF_COUNTRY = "country"
CONF_PROBES = "probes"
CONF_INTERVAL = "interval"
CONF_EXPECTED = "expected"
CONF_PROTOCOL = "protocol"
CONF_PORT = "port"
CONF_PATH = "path"
CONF_METHOD = "method"
SECTION_ADVANCED = "advanced"

# Values of the "expected" setting that are not HTTP status codes.
EXPECT_REPLY = "reply"
EXPECT_NO_REPLY = "no_reply"

PROTOCOLS = {"http": "HTTP", "https": "HTTPS", "http2": "HTTP2"}
PROTOCOL_LABELS = {"http": "HTTP", "https": "HTTPS", "http2": "HTTPS (HTTP/2)"}
METHODS = ["HEAD", "GET"]

DEFAULT_PROBES = 3
MAX_PROBES = 50
DEFAULT_INTERVAL = 15  # minutes
MAX_INTERVAL = 1440  # minutes
