## v1.2.1

### Changed

- The first tests after a start of Home Assistant wait until it has started, to reduce the load during the start.

## v1.2.0

### Added

- The expected result of an HTTP test can be a group of status codes. `2xx`, `3xx`, `4xx` and `5xx` are in the list and `x` can stand for any digit in a typed code, such as `41x`.

## v1.1.0

### Added

- The list of expected results of HTTP tests offers all HTTP status codes, including `418 I'm a teapot` and the codes of Cloudflare (`520` to `526` and `530`). Other codes can still be typed.

### Fixed

- An HTTP test with the `GET` method no longer reports no reply when the server replied, but the page did not finish loading. With **No reply** expected, such a test used to hide that the server is reachable.
- A running test is not thrown away when one request for its result fails.
- Credits are updated even if a test runs more often than every 15 minutes.

## v1.0.2

### Added

- Response time and ping time have `min` and `max` attributes with the shortest and the longest time of the test.

### Fixed

- A probe that fails with *Private IP ranges are not allowed* is ignored instead of being counted as no reply. It happens when a probe in your own network uses a DNS server with local records for the tested address.

### Changed

- The README explains what to expect when you host your own probe.

## v1.0.1

### Changed

- Prepared for a change of device information in future Home Assistant versions. No user-visible change.

### Development

- The installation steps in the README are hidden in the Home Assistant Marketplace.
- Tightened the permissions of the GitHub workflows, pinned the actions they use and added a security policy.
- Unified tests and linting with the other integrations, added Dependabot.

## v1.0.0

Initial release
