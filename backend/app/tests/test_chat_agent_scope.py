"""
Search scope by agent: one agent, all agents, or an agent that does not exist.
Covers the web API and the Telegram webhook, with and without results.
"""
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.telegram import chat_context

CHAT_ID = 4242


@pytest.fixture
def cache_mocks():
    """Redis is not mocked globally, so keep both cache layers out of these tests."""
    with patch("app.services.cache_service.CacheService.get_search_criteria", return_value=None), \
            patch("app.services.cache_service.CacheService.save_search_criteria", return_value=True), \
            patch("app.services.conversation_cache.ConversationCache.save_message") as save_message, \
            patch("app.services.conversation_cache.ConversationCache.track_property_mention") as track:
        yield save_message, track


@pytest.fixture
def search(flexible_client, cache_mocks):
    client, mock_gpt = flexible_client
    mock_gpt.return_value = {"city": "Tel Aviv", "description_filters": []}
    return client, mock_gpt


@pytest.fixture
def telegram(search):
    """Records every message the bot sends instead of calling Telegram."""
    sent = []

    class FakeResponse:
        status_code = 404

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None):
            sent.append(json)
            return FakeResponse()

        async def get(self, url):
            return FakeResponse()

    chat_context.chat_to_agent.clear()
    with patch("app.telegram.webhook.httpx.AsyncClient", FakeClient):
        yield sent
    chat_context.chat_to_agent.clear()


def _agent_with_property(client, email, address, phone="0501234567"):
    agent = {"full_name": email.split("@")[0], "email": email, "password": "pass12345"}
    if phone:
        agent["phone_number"] = phone
    created = client.post("/agents/", json=agent)
    assert created.status_code == 201
    token = client.post("/auth/login", data={"username": email, "password": "pass12345"}).json()["access_token"]
    response = client.post(
        "/properties/",
        json={"city": "Tel Aviv", "address": address, "price": 2000000,
              "rental_estimate": 6000, "yield_percent": 3},
        headers={"Authorization": f"Bearer {token}"},
    )
    # A phoneless agent's create response is part of what these tests exercise
    assert response.status_code == 201
    return created.json()["id"]


def _ask(client, question="apartment in Tel Aviv", **body):
    response = client.post("/gpt/chat/", json={"question": question, **body})
    assert response.status_code == 200
    return response.json()


def _addresses(body):
    return sorted(p["address"] for p in body["results"])


class TestApiSearchScope:
    def test_no_agent_searches_all_agents(self, search, cache_mocks):
        client, _ = search
        _agent_with_property(client, "a@example.com", "Alpha")
        _agent_with_property(client, "b@example.com", "Beta")
        save_message, track = cache_mocks

        body = _ask(client)

        assert _addresses(body) == ["Alpha", "Beta"]
        assert "agent_id" not in body["filters"]
        # An unscoped question belongs to no agent, so nothing is attributed to one
        save_message.assert_not_called()
        track.assert_not_called()

    def test_no_agent_without_results(self, search):
        client, _ = search

        body = _ask(client)

        assert body["results"] == []
        assert "error" not in body

    def test_selected_agent_sees_only_their_properties(self, search, cache_mocks):
        client, _ = search
        agent_a = _agent_with_property(client, "a@example.com", "Alpha")
        _agent_with_property(client, "b@example.com", "Beta")
        _, track = cache_mocks

        body = _ask(client, agent_id=agent_a)

        assert _addresses(body) == ["Alpha"]
        track.assert_called_once_with(agent_a, "Alpha")

    @pytest.mark.parametrize("question, apology", [
        ("apartment in Tel Aviv", "not found"),
        ("דירה בתל אביב", "לא נמצא"),
    ])
    def test_unknown_agent_is_an_error_not_all_agents(self, search, cache_mocks, question, apology):
        client, mock_gpt = search
        _agent_with_property(client, "a@example.com", "Alpha")
        save_message, track = cache_mocks

        body = _ask(client, question, agent_id=str(uuid4()))

        assert body["error"] == "agent_not_found"
        assert body["results"] == []
        assert body["filters"] == {}
        assert apology in body["message"]
        # No LLM quota is spent on a search that cannot run
        mock_gpt.assert_not_called()
        save_message.assert_not_called()
        track.assert_not_called()

    def test_unknown_agent_without_any_properties(self, search):
        client, _ = search

        body = _ask(client, agent_id=str(uuid4()))

        assert body["error"] == "agent_not_found"

    def test_agent_without_phone_does_not_break_all_agents_search(self, search):
        client, _ = search
        _agent_with_property(client, "a@example.com", "Alpha")
        _agent_with_property(client, "nophone@example.com", "Beta", phone=None)

        body = _ask(client)

        assert _addresses(body) == ["Alpha", "Beta"]


def _say(client, text):
    response = client.post("/telegram/webhook", json={"message": {"text": text, "chat": {"id": CHAT_ID}}})
    assert response.status_code == 200


def _choose(client, agent_id):
    response = client.post("/telegram/webhook", json={"callback_query": {
        "id": "q1",
        "data": f"select_agent:{agent_id}",
        "message": {"message_id": 1, "chat": {"id": CHAT_ID}},
    }})
    assert response.status_code == 200


def _texts(sent):
    return "\n".join(m.get("text", "") for m in sent)


class TestTelegramSearchScope:
    def test_all_agents_with_results(self, search, telegram, cache_mocks):
        client, _ = search
        _agent_with_property(client, "a@example.com", "Alpha")
        _agent_with_property(client, "nophone@example.com", "Beta", phone=None)
        _choose(client, "all")
        telegram.clear()

        _say(client, "apartment in Tel Aviv")

        texts = _texts(telegram)
        assert "Found 2 properties" in texts
        assert "Alpha" in texts and "Beta" in texts
        assert "Phone: N/A" in texts
        cache_mocks[1].assert_not_called()

    def test_all_agents_without_results(self, search, telegram):
        client, _ = search
        _choose(client, "all")
        telegram.clear()

        _say(client, "apartment in Tel Aviv")

        assert "Found 0 properties" in _texts(telegram)

    def test_selected_agent_sees_only_their_properties(self, search, telegram):
        client, _ = search
        agent_a = _agent_with_property(client, "a@example.com", "Alpha")
        _agent_with_property(client, "b@example.com", "Beta")
        _choose(client, agent_a)
        telegram.clear()

        _say(client, "apartment in Tel Aviv")

        texts = _texts(telegram)
        assert "Alpha" in texts and "Beta" not in texts

    @pytest.mark.parametrize("has_properties", [True, False])
    def test_unknown_agent_shows_error_and_agent_menu(self, search, telegram, has_properties):
        client, mock_gpt = search
        if has_properties:
            _agent_with_property(client, "a@example.com", "Alpha")
        _say(client, f"/start {uuid4()}")
        telegram.clear()

        _say(client, "apartment in Tel Aviv")

        texts = _texts(telegram)
        assert "The selected agent was not found" in texts
        assert "Alpha" not in texts
        mock_gpt.assert_not_called()
        # Offers a way out: pick an agent again
        if has_properties:
            assert any("reply_markup" in m for m in telegram)
