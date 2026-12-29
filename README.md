# livekit-plugins-klyvo

Give your [LiveKit Agents](https://github.com/livekit/agents) voice agent a face.
[Klyvo](https://klyvo-ai.com) talking avatars follow the agent's own voice, with lip sync,
blinking and emotions. Use one of the ready-made avatars or create your own from a single photo.

## How it works

Your agent keeps its own STT, LLM, TTS (or realtime model) and audio track. `AvatarSession` opens a Klyvo session with your API key on
your server and publishes it in the agent's participant attributes (`klyvo.session`,
`klyvo.avatar`, `klyvo.api`). Your frontend shows the avatar with the `<klyvo-avatar>`
element. The session ends when the job shuts down.

Everyone in the room can read the agent's attributes, so any participant can end the avatar session or make the agent open a new one (up to `max_sessions`). Use it in rooms with your agent and the people it talks to.

## Installation

```bash
pip install livekit-plugins-klyvo
```

## Prerequisites

In the [Klyvo dashboard](https://app.klyvo-ai.com) (free plan available), create an API key
and copy the ID of an avatar.

| Environment variable | Required | |
|---|---|---|
| `KLYVO_API_KEY` | yes | Your Klyvo API key (server only, never sent to the frontend) |
| `KLYVO_AVATAR_ID` | if you don't pass `avatar_id` | A ready-made avatar or one of yours |
| `KLYVO_BASE_URL` | no | Another Klyvo API address (default `https://api.klyvo-ai.com`) |

## Usage

### Agent

```python
from livekit.agents import AgentSession
from livekit.plugins import klyvo

async def entrypoint(ctx):
    session = AgentSession(...)  # your STT, LLM and TTS, or a realtime model

    avatar = klyvo.AvatarSession(avatar_id="AVATAR_ID")  # reads KLYVO_API_KEY
    await avatar.start(session, room=ctx.room)

    await session.start(agent=MyAgent(), room=ctx.room)
```

| Parameter | Default | |
|---|---|---|
| `avatar_id` | `KLYVO_AVATAR_ID` | The avatar to show |
| `api_key` | `KLYVO_API_KEY` | Your Klyvo API key |
| `max_duration_s` | Klyvo's default (3600) | The avatar session ends after this many seconds |
| `max_idle_s` | Klyvo's default (300) | The avatar session ends after this much silence |
| `max_sessions` | 10 | Sessions one agent may open, counting the first. `1` never opens another |
| `mood` | the avatar's mood | `"receptive"`, `"neutral"` or `"irritated"` |

When a session is over (the page was refreshed, a long silence, or `max_duration_s`), the page asks
the agent for a new one and the avatar comes back; after a silence, when someone talks again. Each
new session uses at least one minute of your plan, so `max_sessions` limits them.

By default, `AgentSession` closes when the person leaves the room, and refreshing the page counts as
leaving: a closed agent gets no new avatar session. To keep the same conversation after a refresh,
start it with `close_on_disconnect` off:

```python
from livekit.agents import room_io

await session.start(
    agent=MyAgent(),
    room=ctx.room,
    room_options=room_io.RoomOptions(close_on_disconnect=False),
)
```

If Klyvo refuses the session (for example, no minutes left on the free plan) or does not
answer in time (the request gives up within 30 seconds), `start()` raises
`klyvo.KlyvoException` with `code`, `status` and `retryable`. Catch it to keep the agent
talking without the avatar. In console mode there is no frontend, so `start()` does nothing.

### Frontend

Load the Klyvo player, add the `<klyvo-avatar>` element and connect it to the
`livekit-client` `Room`:

```html
<script src="https://api.klyvo-ai.com/v1/player/klyvo-avatar.js"></script>
<script src="https://api.klyvo-ai.com/v1/player/klyvo-connect.js"></script>

<klyvo-avatar id="avatar" style="width: 360px; height: 360px"></klyvo-avatar>
```

```javascript
import { Room } from "livekit-client";

const room = new Room();
const stop = KlyvoConnect.livekit(room, "#avatar"); // reads the agent's attributes
await room.connect(url, token);
await room.localParticipant.setMicrophoneEnabled(true);
```

Leave the agent's audio as it is: the avatar plays the voice in sync with its mouth and mutes
the page's copy (pass `{ play: false }` as a third argument to keep the page playing it). Call `stop()` and
`document.querySelector("#avatar").end()` when you leave the room.

## Example

A complete agent you can run as is: [`examples/agent.py`](examples/agent.py) talks with
Gemini Live as Ethan, a ready-made avatar (voice Umbriel), and
[`examples/web.py`](examples/web.py) serves the page, with the avatar, the conversation as text
and a microphone button. You need a LiveKit project (or a local `livekit-server --dev`), a
Google AI Studio key and a Klyvo API key.

```bash
pip install livekit-plugins-klyvo "livekit-agents[google]~=1.9" python-dotenv
cp examples/env.example .env   # fill in the keys
python examples/agent.py dev    # the agent
python examples/web.py          # the page, at http://localhost:7890
```

To use another avatar, set `KLYVO_AVATAR_ID` (and `GEMINI_VOICE` for its voice).

`examples/web.py` is for local testing only. In production, issue LiveKit tokens from your own
backend, behind your login.

## Compatibility

Tested with LiveKit Agents v1.9.2 (Python 3.12), `livekit-client` 2.x and klyvo 0.1.4.

## License

Apache-2.0. Maintained by [Klyvo](https://klyvo-ai.com).
