"""Agent management and conversation history are private to the owning agent."""
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from jose import jwt

from app.utils.jwt import ALGORITHM, SECRET_KEY

OWNER = {"full_name": "Owner Agent", "email": "owner@example.com",
         "password": "password123", "phone_number": "0501111111"}
OTHER = {"full_name": "Other Agent", "email": "other@example.com",
         "password": "password123", "phone_number": "0502222222"}

PRIVATE_ROUTES = [
    ("get", "/agents/{id}", None),
    ("put", "/agents/{id}", {"full_name": "Changed"}),
    ("delete", "/agents/{id}", None),
    ("get", "/gpt/conversations/{id}", None),
    ("delete", "/gpt/conversations/{id}", None),
]


def _register(client, data):
    agent_id = client.post("/agents/", json=data).json()["id"]
    token = client.post("/auth/login", data={
        "username": data["email"], "password": data["password"]
    }).json()["access_token"]
    return agent_id, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def agents(client):
    return _register(client, OWNER), _register(client, OTHER)


@pytest.fixture
def conversation_store():
    """Redis is not mocked by the suite, so stub the store and record access."""
    with patch("app.services.conversation_cache.ConversationCache.get_agent_conversations",
               return_value=[{"id": "c1", "messages": []}]) as read, \
            patch("app.services.conversation_cache.ConversationCache.delete_agent_conversations",
                  create=True, return_value=1) as delete:
        yield read, delete


def _call(client, method, path, body, headers=None):
    kwargs = {"headers": headers or {}}
    if body is not None:
        kwargs["json"] = body
    return client.request(method.upper(), path, **kwargs)


def _assert_untouched(client, agent_id, headers, conversation_store):
    read, delete = conversation_store
    read.assert_not_called()
    delete.assert_not_called()
    agent = client.get(f"/agents/{agent_id}", headers=headers)
    assert agent.status_code == 200
    assert agent.json()["full_name"] == OWNER["full_name"]


@pytest.mark.parametrize("method,path,body", PRIVATE_ROUTES)
def test_anonymous_is_rejected(client, agents, conversation_store, method, path, body):
    (owner_id, owner), _ = agents

    response = _call(client, method, path.format(id=owner_id), body)

    assert response.status_code == 401
    _assert_untouched(client, owner_id, owner, conversation_store)


@pytest.mark.parametrize("method,path,body", PRIVATE_ROUTES)
def test_another_agent_is_rejected(client, agents, conversation_store, method, path, body):
    (owner_id, owner), (_, other) = agents

    response = _call(client, method, path.format(id=owner_id), body, other)

    assert response.status_code == 404
    assert OWNER["email"] not in response.text
    _assert_untouched(client, owner_id, owner, conversation_store)


@pytest.mark.parametrize("token", [
    "not-a-jwt",
    jwt.encode({"sub": OWNER["email"], "exp": datetime.utcnow() - timedelta(minutes=1)},
               SECRET_KEY, algorithm=ALGORITHM),
    jwt.encode({"sub": OWNER["email"]}, "wrong-key", algorithm=ALGORITHM),
])
def test_bad_token_is_rejected(client, agents, token):
    (owner_id, _), _ = agents

    response = client.get(f"/agents/{owner_id}", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


def test_owner_can_read_update_and_delete(client, agents):
    (owner_id, owner), _ = agents

    assert client.get(f"/agents/{owner_id}", headers=owner).json()["email"] == OWNER["email"]
    updated = client.put(f"/agents/{owner_id}", json={"full_name": "New Name"}, headers=owner)
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "New Name"
    assert client.delete(f"/agents/{owner_id}", headers=owner).status_code == 204


def test_owner_reads_own_conversations(client, agents, conversation_store):
    (owner_id, owner), _ = agents
    read, _ = conversation_store

    response = client.get(f"/gpt/conversations/{owner_id}", headers=owner)

    assert response.status_code == 200
    assert response.json()["count"] == 1
    read.assert_called_once_with(owner_id, 10)


def test_public_picker_exposes_only_id_and_name(client, agents):
    response = client.get("/agents/")

    assert response.status_code == 200
    assert {a["full_name"] for a in response.json()} == {OWNER["full_name"], OTHER["full_name"]}
    assert all(set(a) == {"id", "full_name"} for a in response.json())


def test_health_check_is_reachable(client):
    response = client.get("/agents/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
