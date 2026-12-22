# Changelog

## 0.1.1 (2026-12-21)

- Fix: `avatar.start()` before `session.start()` failed with "cannot access local participant
  before connecting". It now connects the job to the room when needed.

## 0.1.0 (2026-12-12)

- First release: `AvatarSession` opens a Klyvo session for the agent and publishes it in
  the agent's participant attributes; the session ends when the job shuts down.
