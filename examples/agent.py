"""A LiveKit voice agent with a Klyvo talking avatar, using Gemini Live.

    python examples/agent.py dev

Needs LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, GOOGLE_API_KEY and KLYVO_API_KEY
(see env.example). Without KLYVO_AVATAR_ID it uses Ethan, a ready-made avatar, with the
Gemini voice Umbriel. Open the page served by examples/web.py to talk to it.
"""

from __future__ import annotations

import asyncio
import os

from dotenv import load_dotenv
from klyvo import Klyvo, KlyvoError
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, cli
from livekit.plugins import google, klyvo

load_dotenv()

INSTRUCTIONS = (
    "You are a friendly assistant with a face, talking with a visitor by voice. "
    "Your replies are spoken aloud: no emojis, lists or formatting. "
    "Keep answers short and conversational."
)
DEFAULT_AVATAR = "Ethan"  # a ready-made avatar; its voice is Umbriel
_picked: tuple[str, str] | None = None


def pick_avatar() -> tuple[str | None, str]:
    """KLYVO_AVATAR_ID, or the ready-made Ethan. Returns (avatar ID or None, name).

    Looked up once per process; on failure the conversation goes on without the avatar.
    """
    global _picked
    avatar_id = os.getenv("KLYVO_AVATAR_ID", "").strip()
    if avatar_id:
        return avatar_id, ""
    if _picked is None:
        try:
            for avatar in Klyvo(timeout=10, retries=1).ready_made_avatars():
                if avatar.name.lower() == DEFAULT_AVATAR.lower():
                    _picked = (avatar.id, avatar.name)
                    break
        except KlyvoError as error:
            print(
                f"Klyvo: could not list the ready-made avatars ({error.code or error}); "
                "check KLYVO_API_KEY, or set KLYVO_AVATAR_ID"
            )
            return None, ""
        if _picked is None:
            print("Klyvo: no ready-made Ethan found; set KLYVO_AVATAR_ID")
            return None, ""
    return _picked


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    avatar_id, name = await asyncio.to_thread(pick_avatar)
    session = AgentSession(
        # Pin the realtime model (set GEMINI_MODEL to change it).
        llm=google.realtime.RealtimeModel(
            model=os.getenv("GEMINI_MODEL", "gemini-3.8-live"),
            voice=os.getenv("GEMINI_VOICE", "Umbriel"),
        ),
    )

    # The Klyvo avatar: opens the session with KLYVO_API_KEY (which stays here) and
    # publishes it in this agent's attributes, where the page reads it.
    if avatar_id:
        try:
            avatar = klyvo.AvatarSession(avatar_id=avatar_id)
            await avatar.start(session, room=ctx.room)
        except klyvo.KlyvoException as error:
            print(f"avatar unavailable ({error.code}); talking without it")

    instructions = INSTRUCTIONS + (f" Your name is {name}." if name else "")
    await session.start(agent=Agent(instructions=instructions), room=ctx.room)
    await session.generate_reply(instructions="Greet the visitor in one short sentence.")


if __name__ == "__main__":
    cli.run_app(server)
