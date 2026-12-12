from __future__ import annotations

import pytest
from klyvo import KlyvoError, LimitExceeded, NetworkError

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

    async def set_attributes(self, attributes: dict[str, str]) -> None:
        self.attributes.update(attributes)


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()
        self.connected = True

    def isconnected(self) -> bool:
        return self.connected


def test_plugin_is_registered() -> None:
    assert klyvo.__version__ == "0.1.0"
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
    with pytest.raises(KlyvoException):
        AvatarSession(client=FakeKlyvo())
    with pytest.raises(KlyvoException):
        AvatarSession(avatar_id="av1")
