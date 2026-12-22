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
_LATE_END_WAIT_S = 5.0
# start() runs before the agent talks: never hold it for long if Klyvo is slow
_OPEN_TIMEOUT_S = 15.0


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
            raise KlyvoException("avatar_id is required (or set KLYVO_AVATAR_ID)", code="missing_avatar_id", status=400)
        self._avatar_id = avatar
        if client is None:
            key = api_key if utils.is_given(api_key) else os.getenv("KLYVO_API_KEY", "")
            if not key:
                raise KlyvoException("api_key is required (or set KLYVO_API_KEY)", code="missing_api_key", status=400)
            try:
                client = Klyvo(api_key=key, timeout=_OPEN_TIMEOUT_S, retries=2)
            except KlyvoError as error:
                raise KlyvoException(f"invalid Klyvo API key: {error}", code="invalid_api_key", status=400) from error
            except ValueError as error:
                raise KlyvoException(f"invalid KLYVO_BASE_URL: {error}", code="invalid_base_url", status=400) from error
        self._client = client
        self._options: dict[str, Any] = {"ttl_s": _SESSION_TTL_S}
        for name, value in (("max_duration_s", max_duration_s), ("max_idle_s", max_idle_s), ("mood", mood)):
            if utils.is_given(value):
                self._options[name] = value
        self._session: Session | None = None
        self._room: rtc.Room | None = None
        self._lock = asyncio.Lock()
        self._shutdown_registered = False
        self._late: set[asyncio.Future[Any]] = set()
        self._opening: set[asyncio.Future[Any]] = set()

    @property
    def avatar_id(self) -> str:
        """The Klyvo avatar shown by this session."""
        return self._avatar_id

    @property
    def session(self) -> Session | None:
        """The open Klyvo session, if any."""
        return self._session

    @property
    def provider(self) -> str:
        """The avatar provider name, ``"klyvo"``."""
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
        agent is not connected yet (call ``ctx.connect(...)`` first to use your own options). In
        console mode there is no frontend, so it does nothing. Raises ``KlyvoException`` if Klyvo
        refuses the session (for example, no minutes left on the free plan) or does not answer in
        time; catch it to keep the agent talking without the avatar.
        """
        if room is None:
            raise KlyvoException("pass room=ctx.room", code="room_required", status=400)
        async with self._lock:
            job_ctx = get_job_context(required=False)
            if _console_mode(job_ctx, room):
                logger.info("Klyvo avatar skipped in console mode (no frontend)")
                return
            if not self._shutdown_registered:
                if job_ctx is not None:
                    job_ctx.add_shutdown_callback(self.aclose)
                    self._shutdown_registered = True
                else:
                    logger.debug("AvatarSession started outside a job; call aclose() when the agent stops")
            self._room = room
            # the attributes need the agent in the room; AgentSession only connects in session.start()
            if not room.isconnected():
                if job_ctx is None or job_ctx.room is not room:
                    raise KlyvoException("connect to the room before starting the avatar", code="room_not_connected", status=400)
                try:
                    await job_ctx.connect()
                except Exception as error:
                    raise KlyvoException("could not connect to the room", code="room_error") from error
                if not room.isconnected():
                    raise KlyvoException("the agent is not connected to the room", code="room_not_connected", status=400)
            opened = self._session is None
            if opened:
                self._session = await self._open()
                logger.debug("Klyvo session opened", extra={"avatar": self._avatar_id})
            session = self._session
            assert session is not None
            page = session.to_page()
            try:
                await room.local_participant.set_attributes(
                    {ATTRIBUTE_SESSION: page["session"], ATTRIBUTE_AVATAR: page["avatar"], ATTRIBUTE_API: page["api"]}
                )
            except Exception as error:
                if opened:  # nobody can use it: free the concurrent session now
                    self._session = None
                    await self._end(session)
                raise KlyvoException("could not publish the Klyvo session in the room", code="room_error") from error

    async def _open(self) -> Session:
        task = asyncio.ensure_future(self._client.create_session_async(self._avatar_id, **self._options))
        self._opening.add(task)
        task.add_done_callback(self._opening.discard)
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=_OPEN_TIMEOUT_S * 2)
        except asyncio.CancelledError:
            # start() was cancelled: the request keeps running, end the session if it opens
            task.add_done_callback(self._end_late)
            raise
        except asyncio.TimeoutError as error:
            task.add_done_callback(self._end_late)
            raise KlyvoException("Klyvo did not answer in time", code="timeout", status=0) from error
        except KlyvoError as error:
            status = int(getattr(error, "status", 0) or 0)
            code = str(getattr(error, "code", "") or "error")
            if code == "invalid_response":
                status = 502
            raise KlyvoException(f"Klyvo did not open the avatar session: {error}", code=code, status=status) from error
        except Exception as error:  # not expected from the SDK
            raise KlyvoException("unexpected error opening the Klyvo session", code="unexpected", status=500) from error

    def _end_late(self, task: asyncio.Future[Session]) -> None:
        if task.cancelled() or task.exception() is not None:
            return
        ending = asyncio.ensure_future(self._end(task.result()))
        self._late.add(ending)
        ending.add_done_callback(self._late.discard)

    async def _end(self, session: Session) -> None:
        try:
            await asyncio.to_thread(self._client.end_session, session)
        except Exception:  # the session also ends by itself when the page goes quiet
            logger.debug("failed to end the Klyvo session", exc_info=True)

    async def wait_for_join(self, *, timeout: float | None = 30.0) -> None:
        """Same interface as other avatar plugins.

        The avatar is shown by the frontend, so there is nothing to wait for.
        """
        return None

    async def aclose(self) -> None:
        """Clears the attributes and ends the Klyvo session. Safe to call twice.

        Ending the session frees one of the plan's concurrent sessions.
        """
        async with self._lock:
            room, self._room = self._room, None
            session, self._session = self._session, None
        if room is not None:
            try:
                if room.isconnected():
                    await room.local_participant.set_attributes(dict.fromkeys(ATTRIBUTES, ""))
            except Exception:
                logger.debug("failed to clear the Klyvo attributes", exc_info=True)
        if session is not None:
            await self._end(session)
        # a request still opening (start() timed out or was cancelled): wait for it, then end it
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _OPEN_TIMEOUT_S * 2 + _LATE_END_WAIT_S
        while self._opening or self._late:
            left = deadline - loop.time()
            if left <= 0:
                break
            await asyncio.wait(self._opening | self._late, timeout=left)
            await asyncio.sleep(0)  # let the done callbacks queue the ending tasks


def _console_mode(job_ctx: Any, room: rtc.Room) -> bool:
    """True in ``python agent.py console``: a fake job with a stand-in room and no frontend.

    ``livekit.agents.testing.fake_job_context`` with a real room is not console mode.
    """
    return job_ctx is not None and job_ctx.is_fake_job() and type(room) is not rtc.Room
