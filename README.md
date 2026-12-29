# Globalping – Home Assistant Integration

Custom integration for Home Assistant that tests your services from other countries using [Globalping](https://globalping.io). It runs ping, HTTP and HTTPS tests from probes around the world, so you can check that your server is reachable from the internet, or that your geoblocking works.

This is an unofficial integration, not affiliated with Globalping or jsDelivr.

---

<!-- ha-marketplace:exclude-start -->
## Installation

Requires Home Assistant 2025.4.4 or newer.

### Installation via the Home Assistant Marketplace / HACS

1. Open this repository in your Home Assistant. It is added as a custom repository if it is not in the catalog yet:

[![Open this repository in the Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=metaathron&repository=ha-globalping&category=integration)

2. Install the integration and restart Home Assistant.
3. Set up the integration using the UI:

[![Add Integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=globalping)

### Manual Installation

1. Download `globalping.zip` from the [latest release](https://github.com/metaathron/ha-globalping/releases/latest).
2. Extract it to `custom_components/globalping` in the configuration directory of Home Assistant.
3. Restart Home Assistant.
4. Set up the integration using the button above.
<!-- ha-marketplace:exclude-end -->

---

## Setup

### 1. Add the integration

Go to **Settings → Devices & Services**, click **Add Integration** and select **Globalping**. The API token is optional and can be added, changed or removed later using **Reconfigure**.

#### How to get an API token

A token doubles the hourly limit (see [Limits](#limits)) and is required for HTTP tests with a custom path.

1. Sign in to the [Globalping dashboard](https://dash.globalping.io) with your GitHub account. It is free.
2. Open [Tokens](https://dash.globalping.io/tokens) and click **Generate a new token**.
3. Enter a name (e.g. `Home Assistant`), choose the expiration (it can be **Unlimited**) and leave **Origins** empty.
4. Click **Generate token** and copy the token to Home Assistant. The dashboard shows it only once.

When the token expires, Home Assistant asks for a new one.

### 2. Add tests

Tests are added on the page of the integration. Every test is a separate device with its own interval.

#### HTTP(S) test

Click **Add HTTP test** and fill in:

| Setting | Description |
|---|---|
| Name | Optional, the address, protocol and country are used by default |
| Address | Public hostname or IP address, without `http://` and without a path |
| Protocol | HTTP, HTTPS or HTTPS (HTTP/2) |
| Country | Country the test runs from |
| Expected result | One or more status codes from the list (type to search it) or any other code from 100 to 599. An `x` stands for any digit, so `4xx` or `41x` accept a whole group. Or **No reply** for servers that close the connection (such as `444` in nginx). An empty field accepts any reply |
| Number of probes | 1–50, 3 by default |
| Interval | Minutes between tests, 1–1440, 15 by default |
| Path | Advanced, e.g. `/status?full=1`. Most paths require an API token |
| Port | Advanced, the default port of the protocol is used if empty |
| Method | Advanced, `HEAD` (default) or `GET` |

Redirects are not followed, so a redirect from HTTP to HTTPS is reported as `301`. To check both, add one test for HTTP and one for HTTPS.

#### Ping test

Click **Add ping test** and fill in:

| Setting | Description |
|---|---|
| Name | Optional, the address and country are used by default |
| Address | Public hostname or IP address |
| Country | Country the test runs from |
| Expected result | **Reply**, or **No reply** if the address is supposed to be blocked |
| Number of probes | 1–50, 3 by default |
| Interval | Minutes between tests, 1–1440, 15 by default |

### Example: geoblocking

A server that redirects HTTP to HTTPS and returns `403` to visitors from other countries:

| Test | Protocol | Country | Expected result |
|---|---|---|---|
| Works at home | HTTPS | CZ | `200` |
| Redirects at home | HTTP | CZ | `301` |
| Blocked abroad | HTTPS | US | `403` |

Keep a test from an allowed country. Without it, an outage of the server cannot be told from a working block that closes the connection.

Globalping identifies itself with its own `User-Agent`, which cannot be changed. If your server filters user agents, allow it, but only in that filter, not in the country check.

---

## Devices & Entities

### Globalping (hub)

- **Remaining tests** – remaining part of the hourly limit; attributes contain the limit and the time of its renewal
- **Credits** – only with an API token

### Tests (one device per test)

| Entity | Tests | Description |
|---|---|---|
| Availability | all | Whether the address replies. Attributes contain the results of the individual probes |
| Problem | all | Whether the result differs from the expected one |
| Ping time | ping | Average of all probes. The `min` and `max` attributes contain the shortest and the longest time |
| Packet loss | ping | Average of all probes |
| Response code | HTTP | The most common one; an unexpected code takes precedence. `no_reply` (shown as *No reply*) if most of the probes got none. Attributes contain the meaning of the code, the redirect target, server, content type, IP address and error |
| Response time | HTTP | Average of all probes. The `min` and `max` attributes contain the shortest and the longest time |
| Certificate expiration | HTTPS | The earliest one seen |
| Last test | all | Time of the last successful run, with a link to the result |
| Run test | all | Button that runs the test immediately |

A closed connection (nginx `444`), a timeout and an outage look similar from the outside, so the integration does not report `444`. The reason given by the probe is in the `error` attribute.

### How results of several probes are evaluated

- **Availability** is off if most of the probes got no reply.
- **Problem** is on if at least one probe got an unexpected status code (or any reply when none is expected), or if a reply is expected and most of the probes got none.
- Failures of a probe or of its DNS server are ignored, and so is a probe that resolved the address to a private one (see [Hosting your own probe](#hosting-your-own-probe)). If no probe was able to run the test, the entities are *unavailable* instead of reporting an outage. The same applies when Globalping is unreachable or the limit is used up.

### Hosting your own probe

Globalping picks probes in the selected country at random and cannot leave out a specific one. If you host a probe in the same country, some of the tests may run from your own network. Such a test does not tell whether your server is reachable from the internet. This applies regardless of your DNS settings, so use at least 3 probes for tests from your own country.

#### Local DNS records

Every probe resolves the tested address using its own DNS server. Normally, your probe gets the public address like any other one. Only if you have your own DNS records that point the tested hostname to a local address (e.g. in Pi-hole, AdGuard Home or your router), the probe refuses the test with the error *Private IP ranges are not allowed*. The integration ignores such a probe. If it was the only one, the entities are *unavailable*.

#### DNS server of the probe

Let the probe use a public DNS server instead of a filtering one, such as Pi-hole. Your probe also runs tests of other Globalping users, and if your filter blocks the site they test, they get wrong results. It also avoids the error caused by local DNS records.

Add `--dns 8.8.8.8` to the `docker run` command of the probe, or in Docker Compose:

```yaml
services:
  globalping-probe:
    dns:
      - 8.8.8.8
```

Tests run by your probe still come from your network. Their result also depends on whether your router lets local devices reach your public IP address (NAT loopback).

---

## Limits

Each probe counts as one test. The limits are set by Globalping and [may change](https://globalping.io/credits):

| | Without a token | With a token |
|---|---|---|
| Tests per hour | 250 | 500 |
| Shared by | everyone using your public IP address | your account |

A test with 3 probes every 15 minutes uses 12 tests per hour. When the limit is used up, testing continues automatically after it is renewed. See [how to get an API token](#how-to-get-an-api-token). With a token, Globalping spends your credits, if you have any, once the hourly limit is used up.

> **Note:** the tested address is sent to Globalping and results of the measurements are accessible to anyone who has the link.

---

## Support

If you find this integration useful, you can support the development:

[![Buy Me a Coffee](https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png)](https://buymeacoffee.com/metaathron)

---

## License

This project is licensed under the MIT License.

Copyright (c) 2026 [metaathron](https://github.com/metaathron/)

You are free to use, modify, and distribute this software in accordance with the MIT License.

If you find this project useful, attribution and a link back to the original repository are appreciated:
<https://github.com/metaathron/ha-globalping>
