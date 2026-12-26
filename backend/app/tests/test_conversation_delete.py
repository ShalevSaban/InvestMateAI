"""DELETE /gpt/conversations/{agent_id} removes that agent's history and nothing else."""
from unittest.mock import patch

import pytest

from app.services.conversation_cache import ConversationCache


class FakeRedis:
    """The few commands ConversationCache uses, backed by a dict."""

    def __init__(self):
        self.data = {}

    def pipeline(self):
        return FakePipeline(self)

    def rpush(self, key, value):
        self.data.setdefault(key, []).append(value)

    def lrange(self, key, start, end):
        return list(self.data.get(key, []))

    def hsetnx(self, key, field, value):
        self.data.setdefault(key, {}).setdefault(field, value)

    def hincrby(self, key, field, amount):
        bucket = self.data.setdefault(key, {})
        bucket[field] = bucket.get(field, 0) + amount

    def hgetall(self, key):
        return dict(self.data.get(key, {}))

    def zadd(self, key, mapping):
        self.data.setdefault(key, {}).update(mapping)

    def zincrby(self, key, amount, member):
        self.hincrby(key, member, amount)

    def zrange(self, key, start, end):
        scores = self.data.get(key, {})
        return sorted(scores, key=scores.get)

    def zrevrange(self, key, start, end):
        return self.zrange(key, start, end)[::-1]

    def zcard(self, key):
        return len(self.data.get(key, {}))

    def expire(self, key, ttl):
        pass

    def delete(self, *keys):
        return sum(self.data.pop(key, None) is not None for key in keys)


class FakePipeline:
    def __init__(self, redis):
        self.redis, self.calls = redis, []

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, args))

    def execute(self):
        return [getattr(self.redis, name)(*args) for name, args in self.calls]


@pytest.fixture
def redis():
    fake = FakeRedis()
    with patch("app.services.conversation_cache.get_redis_client", return_value=fake):
        yield fake


@pytest.fixture
def owner(client):
    data = {"full_name": "Owner", "email": "owner@example.com",
            "password": "password123", "phone_number": "0501111111"}
    agent_id = client.post("/agents/", json=data).json()["id"]
    token = client.post("/auth/login", data={
        "username": data["email"], "password": data["password"]
    }).json()["access_token"]
    return agent_id, {"Authorization": f"Bearer {token}"}


def _delete(client, owner):
    agent_id, headers = owner
    return client.delete(f"/gpt/conversations/{agent_id}", headers=headers)


def test_deletes_own_history_and_counts_conversations(client, owner, redis):
    agent_id = owner[0]
    ConversationCache.save_message(agent_id, "c1", "user", "3 rooms in Haifa")
    ConversationCache.save_message(agent_id, "c2", "user", "4 rooms in Tel Aviv")
    ConversationCache.track_property_mention(agent_id, "1 Herzl St")
    ConversationCache.save_message("someone-else", "c3", "user", "keep me")

    response = _delete(client, owner)

    assert response.status_code == 200
    assert response.json() == {"message": "Deleted 2 conversations"}
    assert not [k for k in redis.data if agent_id in k or k.startswith(("conv:c1:", "conv:c2:"))]
    assert ConversationCache.get_agent_conversations("someone-else")[0]["id"] == "c3"


def test_expired_conversations_are_not_counted(client, owner, redis):
    ConversationCache.save_message(owner[0], "c1", "user", "q")
    redis.delete("conv:c1:messages", "conv:c1:meta")  # what the TTL does

    assert _delete(client, owner).json() == {"message": "Deleted 0 conversations"}


def test_counts_live_conversations_next_to_expired_ones(client, owner, redis):
    ConversationCache.save_message(owner[0], "c1", "user", "old")
    ConversationCache.save_message(owner[0], "c2", "user", "new")
    redis.delete("conv:c1:messages", "conv:c1:meta")

    assert _delete(client, owner).json() == {"message": "Deleted 1 conversations"}


def test_redis_down_is_reported_not_claimed_as_success(client, owner):
    with patch("app.services.conversation_cache.get_redis_client", return_value=None):
        response = _delete(client, owner)

    assert response.status_code == 503


def test_redis_error_is_reported(client, owner, redis):
    with patch.object(redis, "zrange", side_effect=ConnectionError("boom")):
        response = _delete(client, owner)

    assert response.status_code == 503
