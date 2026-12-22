# Copyright 2026 Klyvo
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations

import asyncio
import os
from typing import Any

from klyvo import Klyvo, KlyvoError, Session
from livekit import rtc
from livekit.agents import NOT_GIVEN, AgentSession, NotGivenOr, get_job_context, utils

from .log import logger

ATTRIBUTE_SESSION = "klyvo.session"
ATTRIBUTE_AVATAR = "klyvo.avatar"
ATTRIBUTE_API = "klyvo.api"
ATTRIBUTES = (ATTRIBUTE_SESSION, ATTRIBUTE_AVATAR, ATTRIBUTE_API)

_SESSION_TTL_S = 600


class KlyvoException(Exception):
    """Raised when Klyvo refuses or cannot open the avatar session.

    ``code`` is Klyvo's error code (for example ``minutes_exhausted``), ``status`` the HTTP
    status (0 for a network error) and ``retryable`` tells whether another try may work.
    """

    def __init__(self, message: str, *, code: str = "", status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.retryable = status == 0 or status == 429 or status >= 500


class AvatarSession:
    """A Klyvo talking avatar for a LiveKit agent.

    The agent keeps its own STT, LLM, TTS (or realtime model) and audio track.
    ``start()`` opens a Klyvo session with your API key and publishes it in the agent's
    participant attributes (``klyvo.session``, ``klyvo.avatar``, ``klyvo.api``). In the
    frontend, the ``<klyvo-avatar>`` element is connected to the room with
    ``KlyvoConnect.livekit(room, "#avatar")``. The session ends when the job shuts down
    or ``aclose()`` is called.

    Arguments left out are read from ``KLYVO_API_KEY`` and ``KLYVO_AVATAR_ID``.
    """

    def __init__(
        self,
        *,
        avatar_id: NotGivenOr[str] = NOT_GIVEN,
        api_key: NotGivenOr[str] = NOT_GIVEN,
        max_duration_s: NotGivenOr[int] = NOT_GIVEN,
        max_idle_s: NotGivenOr[int] = NOT_GIVEN,
        mood: NotGivenOr[str] = NOT_GIVEN,
        client: Klyvo | None = None,
    ) -> None:
        avatar = avatar_id if utils.is_given(avatar_id) else os.getenv("KLYVO_AVATAR_ID", "")
        if not avatar:
            raise KlyvoException("avatar_id is required (or set KLYVO_AVATAR_ID)")
        self._avatar_id = avatar
        if client is None:
            key = api_key if utils.is_given(api_key) else os.getenv("KLYVO_API_KEY", "")
            if not key:
                raise KlyvoException("api_key is required (or set KLYVO_API_KEY)")
            client = Klyvo(api_key=key)
        self._client = client
        self._options: dict[str, Any] = {"ttl_s": _SESSION_TTL_S}
        for name, value in (("max_duration_s", max_duration_s), ("max_idle_s", max_idle_s), ("mood", mood)):
            if utils.is_given(value):
                self._options[name] = value
        self._session: Session | None = None
        self._room: rtc.Room | None = None
        self._lock = asyncio.Lock()

    @property
    def avatar_id(self) -> str:
        return self._avatar_id

    @property
    def session(self) -> Session | None:
        """The open Klyvo session, if any."""
        return self._session

    @property
    def provider(self) -> str:
        return "klyvo"

    @property
    def avatar_identity(self) -> str:
        """Participant that carries the avatar session (the agent)."""
        if self._room is None or not self._room.isconnected():
            return ""
        return self._room.local_participant.identity or ""

    async def start(self, agent_session: AgentSession | None = None, room: rtc.Room | None = None) -> None:
        """Opens the Klyvo session and publishes it in the agent's attributes.

        Call it before or after ``session.start(...)``. Inside a job it connects to the room if the
        agent is not connected yet (call ``ctx.connect(...)`` first to use your own options). Raises ``KlyvoException`` if Klyvo
        refuses the session (for example, no minutes left on the free plan); catch it to keep
        the agent talking without the avatar.
        """
        if room is None:
            raise KlyvoException("pass room=ctx.room")
        async with self._lock:
            if self._room is None:
                job_ctx = get_job_context(required=False)
                if job_ctx is not None:
                    job_ctx.add_shutdown_callback(self.aclose)
                else:
                    logger.debug("AvatarSession started outside a job; call aclose() when the agent stops")
            self._room = room
            # the attributes need the agent in the room; AgentSession only connects in session.start()
            if not room.isconnected():
                job_ctx = get_job_context(required=False)
                if job_ctx is None or job_ctx.room is not room:
                    raise KlyvoException("connect to the room before starting the avatar", code="room_not_connected", status=400)
                await job_ctx.connect()
            if self._session is None:
                try:
                    self._session = await self._client.create_session_async(self._avatar_id, **self._options)
                except KlyvoError as error:
                    status = int(getattr(error, "status", 0) or 0)
                    code = str(getattr(error, "code", "") or "error")
                    raise KlyvoException(f"Klyvo refused the avatar session: {error}", code=code, status=status) from error
                except Exception as error:  # network
                    raise KlyvoException(f"could not reach Klyvo: {error}", code="network", status=0) from error
                logger.debug("klyvo session opened", extra={"avatar": self._avatar_id})
            page = self._session.to_page()
            await room.local_participant.set_attributes(
                {ATTRIBUTE_SESSION: page["session"], ATTRIBUTE_AVATAR: page["avatar"], ATTRIBUTE_API: page["api"]}
            )

    async def wait_for_join(self, *, timeout: float | None = 30.0) -> None:
        """Same interface as other avatar plugins. The avatar is shown by the frontend, so there is nothing to wait for."""
        return None

    async def aclose(self) -> None:
        """Ends the Klyvo session (frees the concurrent session) and clears the attributes. Safe to call twice."""
        async with self._lock:
            room, self._room = self._room, None
            session, self._session = self._session, None
        if session is not None:
            try:
                await asyncio.to_thread(self._client.end_session, session)
            except Exception as error:  # the session also ends by itself when the page goes quiet
                logger.debug("could not end the klyvo session: %s", error)
        if room is not None:
            try:
                if room.isconnected():
                    await room.local_participant.set_attributes({name: "" for name in ATTRIBUTES})
            except Exception as error:
                logger.debug("could not clear the klyvo attributes: %s", error)
