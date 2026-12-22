# Changelog

## 0.1.2 (2026-12-22)

- Fix: `start()` could hold the agent for about a minute when the Klyvo API was slow. The request to
  Klyvo now gives up within 30 seconds with `KlyvoException` (usually `code` `network` or
  `timeout`). If the session still opens after that, or after `start()` was cancelled, the plugin
  ends it; `aclose()` (and the job shutdown) waits for it.
- Fix: in console mode (`python agent.py console`) `start()` no longer joins a room or opens a
  session: there is no frontend to show the avatar.
- Configuration errors (missing avatar ID or API key, invalid key or base URL) are raised as
  `KlyvoException` with `status=400` and `retryable=False`; a failure to connect to the room as
  `KlyvoException(code="room_error")`.
- The example builds the avatar inside its `try`, so a missing setting does not stop the agent.
- `aclose()` clears the attributes (while the agent is still in the room) before ending the session.
- Compatibility: errors from `AvatarSession()` (missing, invalid or badly formatted settings) are now
  always `KlyvoException`, not `klyvo.AuthenticationError` or `ValueError`. The default client
  waits 15 seconds per request instead of 60.

## 0.1.1 (2026-12-21)

- Fix: `avatar.start()` before `session.start()` failed with "cannot access local participant
  before connecting". It now connects the job to the room when needed.

## 0.1.0 (2026-12-12)

- First release: `AvatarSession` opens a Klyvo session for the agent and publishes it in
  the agent's participant attributes; the session ends when the job shuts down.
