"""A LiveKit voice agent with a Klyvo talking avatar, using Gemini Live.

    python examples/agent.py dev

Needs LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, GOOGLE_API_KEY, KLYVO_API_KEY and
KLYVO_AVATAR_ID (see env.example). Open the page served by examples/web.py to talk to it.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, cli
from livekit.plugins import google, klyvo

load_dotenv()

INSTRUCTIONS = (
    "You are a friendly assistant with a face, talking with a visitor by voice. "
    "Keep answers short and conversational."
)

server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    session = AgentSession(
        # Same model as the Pipecat example; without it the plugin falls back to an older,
        # slower preview model.
        llm=google.realtime.RealtimeModel(
            model=os.getenv("GEMINI_MODEL", "gemini-3.8-live"),
            voice=os.getenv("GEMINI_VOICE", "Charon"),
        ),
    )

    # The Klyvo avatar: opens the session with KLYVO_API_KEY (which stays here) and
    # publishes it in this agent's attributes, where the page reads it.
    try:
        avatar = klyvo.AvatarSession()  # KLYVO_AVATAR_ID
        await avatar.start(session, room=ctx.room)
    except klyvo.KlyvoException as error:
        print(f"avatar unavailable ({error.code}); talking without it")

    await session.start(agent=Agent(instructions=INSTRUCTIONS), room=ctx.room)
    await session.generate_reply(instructions="Greet the visitor in one short sentence.")


if __name__ == "__main__":
    cli.run_app(server)
