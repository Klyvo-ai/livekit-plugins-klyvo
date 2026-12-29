from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from klyvo import KlyvoError, LimitExceeded, NetworkError

from livekit import rtc
from livekit.plugins import klyvo
from livekit.plugins.klyvo import ATTRIBUTES, AvatarSession, KlyvoException


class FakeSession:
    def __init__(self, n: int) -> None:
        self.token = f"tok{n}"
        self.avatar_id = "av1"
        self.api_url = "https://api.example"

    def to_page(self) -> dict:
        return {"session": self.token, "avatar": self.avatar_id, "api": self.api_url}


class FakeKlyvo:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.created: list[tuple[str, dict]] = []
        self.ended: list[str] = []

    async def create_session_async(self, avatar_id: str, **options) -> FakeSession:
        if self.error:
            raise self.error
        self.created.append((avatar_id, options))
        return FakeSession(len(self.created))

    def end_session(self, session) -> None:
        self.ended.append(session.token)


class FakeParticipant:
    identity = "agent-1"

    def __init__(self) -> None:
        self.attributes: dict[str, str] = {}
        self.rpc: dict[str, Any] = {}

    def register_rpc_method(self, name: str, handler: Any) -> None:
        self.rpc[name] = handler

    def unregister_rpc_method(self, name: str) -> None:
        self.rpc.pop(name, None)

    async def set_attributes(self, attributes: dict[str, str]) -> None:
        self.attributes.update(attributes)


class FakeRoom:
    """Like rtc.Room: local_participant raises until the room is connected."""

    def __init__(self, connected: bool = True) -> None:
        self.participant = FakeParticipant()
        self.connected = connected
        self.was_connected = connected

    @property
    def local_participant(self) -> FakeParticipant:
        if not (self.connected or self.was_connected):
            raise Exception("cannot access local participant before connecting")
        return self.participant

    def isconnected(self) -> bool:
        return self.connected


def test_plugin_is_registered() -> None:
    assert klyvo.__version__ == "0.1.3"
    assert ATTRIBUTES == ("klyvo.session", "klyvo.avatar", "klyvo.api")


async def test_start_publishes_session_in_agent_attributes() -> None:
    client, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=client, max_duration_s=900, mood="neutral")
    await avatar.start(None, room=room)
    assert room.local_participant.attributes == {
        "klyvo.session": "tok1", "klyvo.avatar": "av1", "klyvo.api": "https://api.example"
    }
    assert client.created == [("av1", {"ttl_s": 600, "max_duration_s": 900, "mood": "neutral"})]
    assert avatar.avatar_identity == "agent-1" and avatar.provider == "klyvo"
    await avatar.wait_for_join()


class FakeJob:
    def __init__(self, room: FakeRoom, fake: bool = False) -> None:
        self.room, self.connects, self.callbacks, self.fake = room, 0, [], fake

    def is_fake_job(self) -> bool:
        return self.fake

    def add_shutdown_callback(self, callback) -> None:
        self.callbacks.append(callback)

    async def connect(self) -> None:
        self.connects += 1
        self.room.connected = self.room.was_connected = True


async def test_start_before_the_agent_session_connects_the_room(monkeypatch) -> None:
    client, room = FakeKlyvo(), FakeRoom(connected=False)
    job = FakeJob(room)
    monkeypatch.setattr("livekit.plugins.klyvo.avatar.get_job_context", lambda required=True: job)
    avatar = AvatarSession(avatar_id="av1", client=client)
    await avatar.start(None, room=room)
    assert job.connects == 1 and room.local_participant.attributes["klyvo.session"] == "tok1"
    assert job.callbacks == [avatar.aclose]


async def test_room_not_connected_outside_a_job_opens_no_session() -> None:
    client, room = FakeKlyvo(), FakeRoom(connected=False)
    avatar = AvatarSession(avatar_id="av1", client=client)
    with pytest.raises(KlyvoException) as info:
        await avatar.start(None, room=room)
    assert info.value.code == "room_not_connected" and client.created == [] and avatar.avatar_identity == ""


async def test_start_twice_reuses_the_session() -> None:
    client, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=client)
    await avatar.start(None, room=room)
    await avatar.start(None, room=room)
    assert len(client.created) == 1


async def test_aclose_ends_session_and_clears_attributes() -> None:
    client, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=client)
    await avatar.start(None, room=room)
    await avatar.aclose()
    await avatar.aclose()  # idempotent
    assert client.ended == ["tok1"]
    assert all(v == "" for v in room.local_participant.attributes.values())
    assert avatar.session is None


async def test_aclose_with_room_already_disconnected() -> None:
    client, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=client)
    await avatar.start(None, room=room)
    room.connected = False
    await avatar.aclose()
    assert client.ended == ["tok1"]


@pytest.mark.parametrize(
    "error, code, retryable",
    [
        (LimitExceeded("no minutes left", code="minutes_exhausted", status=402), "minutes_exhausted", False),
        (LimitExceeded("too many sessions", code="session_limit", status=429), "session_limit", True),
        (NetworkError("timeout", code="network", status=0), "network", True),
        (KlyvoError("boom", code="server_error", status=500), "server_error", True),
        (KlyvoError("bad key", code="invalid_api_key", status=401), "invalid_api_key", False),
    ],
)
async def test_refusal_raises_klyvo_exception(error, code, retryable) -> None:
    room = FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=FakeKlyvo(error))
    with pytest.raises(KlyvoException) as info:
        await avatar.start(None, room=room)
    assert info.value.code == code and info.value.retryable is retryable
    assert room.local_participant.attributes == {}


async def test_room_is_required() -> None:
    with pytest.raises(KlyvoException):
        await AvatarSession(avatar_id="av1", client=FakeKlyvo()).start(None)


def test_avatar_and_key_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("KLYVO_AVATAR_ID", "env-avatar")
    monkeypatch.setenv("KLYVO_API_KEY", "kv_test")
    assert AvatarSession().avatar_id == "env-avatar"


def test_missing_avatar_or_key(monkeypatch) -> None:
    monkeypatch.delenv("KLYVO_AVATAR_ID", raising=False)
    monkeypatch.delenv("KLYVO_API_KEY", raising=False)
    with pytest.raises(KlyvoException) as info:
        AvatarSession(client=FakeKlyvo())
    assert info.value.code == "missing_avatar_id" and info.value.retryable is False
    with pytest.raises(KlyvoException) as info:
        AvatarSession(avatar_id="av1")
    assert info.value.code == "missing_api_key" and info.value.retryable is False


class SlowKlyvo(FakeKlyvo):
    """Answers only after the plugin gave up, like a thread that keeps running."""

    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()

    async def create_session_async(self, avatar_id: str, **options) -> FakeSession:
        await self.release.wait()
        return await super().create_session_async(avatar_id, **options)


async def test_slow_klyvo_does_not_hold_the_agent_and_late_session_is_ended(monkeypatch) -> None:
    monkeypatch.setattr("livekit.plugins.klyvo.avatar._OPEN_TIMEOUT_S", 0.01)
    room, client = FakeRoom(), SlowKlyvo()
    avatar = AvatarSession(avatar_id="av1", client=client)
    with pytest.raises(KlyvoException) as info:
        await avatar.start(None, room=room)
    assert info.value.code == "timeout" and info.value.retryable is True
    assert room.local_participant.attributes == {}
    client.release.set()
    for _ in range(20):
        await asyncio.sleep(0)
        if client.ended:
            break
    await asyncio.sleep(0.05)
    assert client.ended == ["tok1"]


async def test_console_mode_opens_no_session(monkeypatch) -> None:
    client, room = FakeKlyvo(), FakeRoom(connected=False)
    job = FakeJob(room, fake=True)
    monkeypatch.setattr("livekit.plugins.klyvo.avatar.get_job_context", lambda required=True: job)
    avatar = AvatarSession(avatar_id="av1", client=client)
    await avatar.start(None, room=room)
    assert client.created == [] and job.connects == 0 and avatar.session is None


async def test_publish_failure_frees_the_session() -> None:
    client, room = FakeKlyvo(), FakeRoom()

    async def broken(attributes: dict[str, str]) -> None:
        raise RuntimeError("engine closed")

    room.participant.set_attributes = broken
    avatar = AvatarSession(avatar_id="av1", client=client)
    with pytest.raises(KlyvoException) as info:
        await avatar.start(None, room=room)
    assert info.value.code == "room_error" and avatar.session is None and client.ended == ["tok1"]


async def test_cancelled_start_ends_the_session_that_opens_later() -> None:
    room, client = FakeRoom(), SlowKlyvo()
    avatar = AvatarSession(avatar_id="av1", client=client)
    starting = asyncio.ensure_future(avatar.start(None, room=room))
    await asyncio.sleep(0.01)
    starting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await starting
    client.release.set()
    await asyncio.sleep(0.01)
    await avatar.aclose()
    assert client.ended == ["tok1"] and avatar.session is None


async def test_real_room_in_a_fake_job_is_not_console_mode() -> None:
    from livekit import rtc
    from livekit.plugins.klyvo.avatar import _console_mode

    job = FakeJob(FakeRoom(), fake=True)
    assert _console_mode(job, FakeRoom()) is True
    assert _console_mode(job, rtc.Room()) is False
    assert _console_mode(FakeJob(FakeRoom()), FakeRoom()) is False
    assert _console_mode(None, FakeRoom()) is False


def test_invalid_key_or_base_url_is_a_klyvo_exception(monkeypatch) -> None:
    with pytest.raises(KlyvoException) as info:
        AvatarSession(avatar_id="av1", api_key="kv_te st")
    assert info.value.code == "invalid_api_key" and info.value.retryable is False
    monkeypatch.setenv("KLYVO_BASE_URL", "http://api.example")
    with pytest.raises(KlyvoException) as info:
        AvatarSession(avatar_id="av1", api_key="kv_test")
    assert info.value.code == "invalid_base_url" and info.value.retryable is False


async def test_shutdown_callback_registered_once(monkeypatch) -> None:
    room = FakeRoom()
    job = FakeJob(room)
    monkeypatch.setattr("livekit.plugins.klyvo.avatar.get_job_context", lambda required=True: job)
    avatar = AvatarSession(avatar_id="av1", client=FakeKlyvo())
    await avatar.start(None, room=room)
    await avatar.aclose()
    await avatar.start(None, room=room)
    assert len(job.callbacks) == 1


async def test_aclose_waits_for_a_request_still_opening() -> None:
    room, client = FakeRoom(), SlowKlyvo()
    avatar = AvatarSession(avatar_id="av1", client=client)
    starting = asyncio.ensure_future(avatar.start(None, room=room))
    await asyncio.sleep(0.01)
    starting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await starting
    closing = asyncio.ensure_future(avatar.aclose())  # the job shuts down before Klyvo answers
    await asyncio.sleep(0.01)
    assert not closing.done()
    client.release.set()
    await asyncio.wait_for(closing, 1)
    assert client.ended == ["tok1"]


async def test_connect_that_leaves_the_room_disconnected_opens_no_session(monkeypatch) -> None:
    room = FakeRoom(connected=False)
    job = FakeJob(room)

    async def connect_without_connecting() -> None:
        job.connects += 1

    job.connect = connect_without_connecting
    monkeypatch.setattr("livekit.plugins.klyvo.avatar.get_job_context", lambda required=True: job)
    client = FakeKlyvo()
    with pytest.raises(KlyvoException) as info:
        await AvatarSession(avatar_id="av1", client=client).start(None, room=room)
    assert info.value.code == "room_not_connected" and client.created == []


def ask(room: FakeRoom, session: Any) -> Any:
    payload = session if session == "junk" else json.dumps({"session": session})
    return room.participant.rpc["klyvo.new_session"](
        rtc.RpcInvocationData("r1", "caller", payload, 30.0)
    )


async def test_page_gets_a_new_session_when_the_old_one_is_over() -> None:
    http, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=http)
    await avatar.start(None, room=room)
    answer = json.loads(await ask(room, "tok1"))
    assert answer["session"] == "tok2" and answer["avatar"] == "av1" and answer["api"]
    assert room.participant.attributes["klyvo.session"] == "tok2"
    assert http.ended == ["tok1"]
    # a second page that still has the old session gets the open one: nothing else is opened
    assert json.loads(await ask(room, "tok1"))["session"] == "tok2"
    assert len(http.created) == 2


async def test_two_pages_asking_together_open_one_session() -> None:
    http, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=http)
    await avatar.start(None, room=room)
    answers = await asyncio.gather(ask(room, "tok1"), ask(room, "tok1"))
    assert [json.loads(a)["session"] for a in answers] == ["tok2", "tok2"] and len(http.created) == 2


async def test_new_sessions_are_limited() -> None:
    http, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=http, max_sessions=2)
    await avatar.start(None, room=room)
    await ask(room, "tok1")
    with pytest.raises(rtc.RpcError, match="klyvo_session_refused:session_limit"):
        await ask(room, "tok2")
    assert len(http.created) == 2 and avatar.session is not None
    for bad in (0, 51):
        with pytest.raises(KlyvoException, match="max_sessions"):
            AvatarSession(avatar_id="av1", client=http, max_sessions=bad)


async def test_new_session_can_be_asked_again_after_a_failure(monkeypatch) -> None:
    http, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=http, max_sessions=2)
    await avatar.start(None, room=room)
    http.error = NetworkError("down", code="network", status=0)
    with pytest.raises(rtc.RpcError, match="klyvo_session_unavailable:"):
        await ask(room, "tok1")
    assert avatar.session is None
    with pytest.raises(rtc.RpcError, match="unavailable:retry_later"):
        await ask(room, "tok1")
    monkeypatch.setattr(avatar, "_retry_at", 0.0)
    http.error = None
    assert json.loads(await ask(room, "tok1"))["session"] == "tok2"
    with pytest.raises(rtc.RpcError, match="session_limit"):
        await ask(room, "tok2")


async def test_new_session_requests_after_close_or_malformed() -> None:
    http, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=http)
    await avatar.start(None, room=room)
    for bad in ("junk", None, "", 5):
        with pytest.raises(rtc.RpcError, match="invalid_request"):
            await ask(room, bad)
    handler = room.participant.rpc["klyvo.new_session"]
    await avatar.aclose()
    assert room.participant.rpc == {}
    with pytest.raises(rtc.RpcError, match="refused:closed"):
        await handler(rtc.RpcInvocationData("r1", "caller", '{"session": "tok1"}', 30.0))
    assert len(http.created) == 1


class FakeAgentSession:
    def __init__(self) -> None:
        self.handlers: dict[str, list[Any]] = {}

    def on(self, event: str, handler: Any) -> None:
        self.handlers.setdefault(event, []).append(handler)

    def off(self, event: str, handler: Any) -> None:
        self.handlers[event].remove(handler)


async def test_closed_agent_gets_no_new_session_until_started_again() -> None:
    http, room, agent = FakeKlyvo(), FakeRoom(), FakeAgentSession()
    avatar = AvatarSession(avatar_id="av1", client=http)
    await avatar.start(agent, room=room)
    await avatar.start(agent, room=room)
    assert len(agent.handlers["close"]) == 1
    agent.handlers["close"][0](None)
    with pytest.raises(rtc.RpcError, match="refused:agent_closed"):
        await ask(room, "tok1")
    assert len(http.created) == 1
    await avatar.start(FakeAgentSession(), room=room)
    assert json.loads(await ask(room, "tok1"))["session"] == "tok2"


async def test_slow_end_does_not_hold_the_page(monkeypatch) -> None:
    monkeypatch.setattr("livekit.plugins.klyvo.avatar._END_WAIT_S", 0.05)
    http, room = FakeKlyvo(), FakeRoom()
    avatar = AvatarSession(avatar_id="av1", client=http)
    await avatar.start(None, room=room)
    release, ended = asyncio.Event(), []

    async def slow_end(session: Any) -> None:
        await release.wait()
        ended.append(session.token)

    monkeypatch.setattr(avatar, "_end", slow_end)
    assert json.loads(await ask(room, "tok1"))["session"] == "tok2"
    assert ended == []
    release.set()
    await avatar.aclose()
    assert sorted(ended) == ["tok1", "tok2"]
