"""A password changed through PUT /agents/{id} must keep working at login."""
from werkzeug.security import generate_password_hash

from app.database import get_db
from app.main import app
from app.models.agent import Agent

EMAIL = "pwd@example.com"


def _register(client):
    agent_id = client.post("/agents/", json={
        "full_name": "Pwd Agent", "email": EMAIL,
        "password": "old-password", "phone_number": "0501111111",
    }).json()["id"]
    token = _login(client, "old-password").json()["access_token"]
    return agent_id, {"Authorization": f"Bearer {token}"}


def _login(client, password):
    return client.post("/auth/login", data={"username": EMAIL, "password": password})


def _set_hash(agent_id, password_hash):
    db = next(app.dependency_overrides[get_db]())  # the test database
    db.get(Agent, agent_id).password_hash = password_hash
    db.commit()
    db.close()


def test_updated_password_works_and_old_one_stops(client):
    agent_id, headers = _register(client)

    response = client.put(f"/agents/{agent_id}", json={"password": "new-password"}, headers=headers)

    assert response.status_code == 200
    assert _login(client, "new-password").status_code == 200
    assert _login(client, "old-password").status_code == 401


def test_account_with_legacy_werkzeug_hash_can_log_in(client):
    """Accounts updated before the fix hold a werkzeug hash."""
    agent_id, _ = _register(client)
    _set_hash(agent_id, generate_password_hash("changed-earlier"))

    assert _login(client, "changed-earlier").status_code == 200
    assert _login(client, "wrong").status_code == 401


def test_unreadable_hash_is_rejected_not_a_crash(client):
    agent_id, _ = _register(client)

    for broken in ("garbage", "unknown$salt$hash"):
        _set_hash(agent_id, broken)
        assert _login(client, "anything").status_code == 401
