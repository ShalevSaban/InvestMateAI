import pytest
from unittest.mock import patch


@pytest.fixture
def isolated_cache():
    """
    The suite does NOT mock Redis, so these tests would otherwise read criteria
    cached by a real run (or write test data into a live instance). Patch both
    the criteria cache and the conversation writes so the LLM mock is what
    actually drives the assertions.
    """
    with patch("app.services.cache_service.CacheService.get_search_criteria", return_value=None), \
            patch("app.services.cache_service.CacheService.save_search_criteria", return_value=True), \
            patch("app.services.conversation_cache.ConversationCache.save_message"), \
            patch("app.services.conversation_cache.ConversationCache.track_property_mention"):
        yield


class TestCriteriaExtractionFailure:
    """
    Regression guard: a failed LLM call used to fall through to an unfiltered
    search, returning every property as if nothing had gone wrong, and the
    failure was cached for CRITERIA_TTL_DAYS. See docs/decisions.md 2026-09-12.
    """

    def _agent_id(self, client):
        agents = client.get("/agents/").json()
        return next(a["id"] for a in agents if a["email"] == "test@example.com")

    def _create_property(self, client, auth_token):
        return client.post(
            "/properties/",
            json={
                "city": "Tel Aviv",
                "address": "Dizengoff",
                "price": 2500000,
                "rental_estimate": 7000,
                "yield_percent": 3.4,
            },
            headers={"Authorization": f"Bearer {auth_token}"},
        )

    def test_provider_error_does_not_dump_all_properties(self, flexible_client, auth_token, isolated_cache):
        """A provider failure must return zero results, not the whole table"""
        client, mock_gpt = flexible_client
        assert self._create_property(client, auth_token).status_code == 201

        mock_gpt.return_value = {"_error": "provider rejected the request"}

        response = client.post("/gpt/chat/", json={
            "question": "apartment in Tel Aviv",
            "agent_id": self._agent_id(client),
        })

        assert response.status_code == 200
        body = response.json()
        assert body["error"] == "criteria_extraction_failed"
        assert body["results"] == []
        assert body["filters"] == {}

    def test_unparsable_model_output_does_not_dump_all_properties(self, flexible_client, auth_token, isolated_cache):
        """Model output with no JSON object is also a failure, not an empty filter set"""
        client, mock_gpt = flexible_client
        assert self._create_property(client, auth_token).status_code == 201

        mock_gpt.return_value = {"_raw": "I'm sorry, I cannot help with that."}

        response = client.post("/gpt/chat/", json={
            "question": "apartment in Tel Aviv",
            "agent_id": self._agent_id(client),
        })

        assert response.status_code == 200
        assert response.json()["results"] == []

    def test_all_null_criteria_still_searches(self, flexible_client, auth_token, isolated_cache):
        """Valid criteria that happen to be all-null ("show everything") must NOT be treated as a failure"""
        client, mock_gpt = flexible_client
        assert self._create_property(client, auth_token).status_code == 201

        mock_gpt.return_value = {
            "city": None,
            "max_price": None,
            "property_type": None,
            "description_filters": [],
        }

        response = client.post("/gpt/chat/", json={
            "question": "show all properties",
            "agent_id": self._agent_id(client),
        })

        assert response.status_code == 200
        body = response.json()
        assert "error" not in body
        assert len(body["results"]) == 1

    def test_poisoned_cache_entry_is_not_served(self, flexible_client, auth_token):
        """A failure cached by an older build must not resurface as an unfiltered dump"""
        client, mock_gpt = flexible_client
        assert self._create_property(client, auth_token).status_code == 201
        mock_gpt.return_value = {"_error": "provider still down"}

        with patch("app.services.cache_service.CacheService.get_search_criteria",
                   return_value={"_error": "cached by a previous build"}):
            response = client.post("/gpt/chat/", json={
                "question": "apartment in Tel Aviv",
                "agent_id": self._agent_id(client),
            })

        assert response.status_code == 200
        body = response.json()
        assert body["error"] == "criteria_extraction_failed"
        assert body["results"] == []

    def test_poisoned_cache_entry_is_retried_and_overwritten(self, flexible_client, auth_token, isolated_cache):
        """Once the provider recovers, a cached failure must heal itself instead of erroring until its TTL"""
        client, mock_gpt = flexible_client
        assert self._create_property(client, auth_token).status_code == 201
        mock_gpt.return_value = {"city": "Tel Aviv", "description_filters": []}

        with patch("app.services.cache_service.CacheService.get_search_criteria",
                   return_value={"_error": "cached by a previous build"}), \
                patch("app.services.cache_service.CacheService.save_search_criteria") as save:
            response = client.post("/gpt/chat/", json={
                "question": "apartment in Tel Aviv",
                "agent_id": self._agent_id(client),
            })

        assert response.status_code == 200
        body = response.json()
        assert "error" not in body
        assert len(body["results"]) == 1
        save.assert_called_once_with("apartment in Tel Aviv", mock_gpt.return_value)

    def test_failed_criteria_are_never_cached(self):
        """The cache layer refuses failures regardless of whether Redis is reachable"""
        from app.services.cache_service import CacheService

        assert CacheService.save_search_criteria("q", {"_error": "boom"}) is False
        assert CacheService.save_search_criteria("q", {"_raw": "no json here"}) is False
        assert CacheService.save_search_criteria("q", {}) is False


class TestGPTChat:
    def test_chat_endpoint(self, client, auth_token):
        """Test GPT chat endpoint"""
        headers = {"Authorization": f"Bearer {auth_token}"}

        response = client.post("/gpt/chat/",
                               json={"question": "Show me apartments in Tel Aviv"},
                               headers=headers)
        assert response.status_code == 200
        assert "message" in response.json()

    def test_chat_with_different_scenarios(self, flexible_client, auth_token):
        """Test chat with different GPT responses"""
        client, mock_gpt = flexible_client
        headers = {"Authorization": f"Bearer {auth_token}"}

        # Test scenario 1: Price filters
        mock_gpt.return_value = {
            "city": "Tel Aviv",
            "min_price": 1000000,
            "max_price": 2000000,
            "description_filters": ["pool", "balcony"]
        }

        response = client.post("/gpt/chat/",
                               json={"question": "Apartments with pool, 1-2M"},
                               headers=headers)
        assert response.status_code == 200
        assert response.json()["filters"]["min_price"] == 1000000

        # Test scenario 2: Rental focused
        mock_gpt.return_value = {
            "city": "Haifa",
            "rental_estimate_max": 5000,
            "yield_percent": 4.0,
            "description_filters": []
        }

        response = client.post("/gpt/chat/",
                               json={"question": "Investment properties in Haifa"},
                               headers=headers)
        assert response.status_code == 200
        assert response.json()["filters"]["rental_estimate_max"] == 5000