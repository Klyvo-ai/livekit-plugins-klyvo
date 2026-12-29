# Changelog

## 0.1.3 (2026-12-29)

- Fix: the avatar did not come back after its session was over (page refresh while the agent stays
  in the room, a long silence or the maximum duration), although the agent kept talking. The page
  (`KlyvoConnect.livekit`) now asks for a new session over the RPC method `klyvo.new_session`, and
  the plugin opens and publishes it. New option `max_sessions` (default 10) limits the sessions one
  agent opens; `max_sessions=1` never opens another.
- A closed `AgentSession` gets no new avatar session. To keep the conversation after a page refresh,
  start it with `room_io.RoomOptions(close_on_disconnect=False)` (see the README).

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
