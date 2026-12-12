"""PostgreSQL-backed API key issuance, auth, and tenant isolation tests."""

import hashlib
from uuid import UUID

from app.models.api_key import ApiKey
from app.models.user import User
from app.services import api_keys as api_key_service

from tests.integration.helpers import create_authenticated_user


def _create_key(client, token: str, name: str = "integration") -> dict[str, object]:
    response = client.post(
        "/v1/api-keys",
        json={"name": name},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_api_key_create_list_authenticate_and_revoke(db_client, db_session, monkeypatch) -> None:
    user_id, token = create_authenticated_user(db_client, "api-key-owner@example.com")
    first = _create_key(db_client, token)
    raw_key = str(first["key"])
    assert len(raw_key.split("_", 2)[2]) == 43
    key_id = UUID(str(first["id"]))
    stored = db_session.get(ApiKey, key_id)
    assert stored is not None
    assert stored.user_id == UUID(user_id)
    assert stored.key_hash == hashlib.sha256(raw_key.encode()).hexdigest()
    assert raw_key not in stored.key_hash
    assert stored.last_used_at is None

    listed = db_client.get("/v1/api-keys", headers={"Authorization": f"Bearer {token}"})
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert "key" not in listed.json()[0]
    assert "key_hash" not in listed.json()[0]
    assert listed.json()[0]["last_used_at"] is None

    # Force one existing prefix to prove the service allocates a fresh one.
    prefixes = iter([str(first["prefix"]), "f" * 12])
    monkeypatch.setattr(api_key_service.secrets, "token_hex", lambda _n: next(prefixes))
    second = _create_key(db_client, token, name="collision retry")
    assert second["prefix"] != first["prefix"]

    secret_position = raw_key.index("_", 5) + 1
    replacement = "a" if raw_key[secret_position] != "a" else "b"
    malformed_secret = raw_key[:secret_position] + replacement + raw_key[secret_position + 1 :]
    failed_auth = db_client.get("/v1/api-key/whoami", headers={"X-API-Key": malformed_secret})
    assert failed_auth.status_code == 401
    db_session.expire(stored)
    assert stored.last_used_at is None

    identity = db_client.get("/v1/api-key/whoami", headers={"X-API-Key": raw_key})
    assert identity.status_code == 200
    assert identity.json() == {"user_id": user_id, "api_key_id": str(key_id)}
    db_session.expire(stored)
    assert stored.last_used_at is not None

    assert (
        db_client.delete(
            f"/v1/api-keys/{key_id}", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 204
    )
    assert (
        db_client.delete(
            f"/v1/api-keys/{key_id}", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 204
    )
    revoked_auth = db_client.get("/v1/api-key/whoami", headers={"X-API-Key": raw_key})
    assert revoked_auth.status_code == 401


def test_api_key_missing_malformed_and_unknown_return_401(db_client) -> None:
    assert db_client.get("/v1/api-key/whoami").status_code == 401
    assert (
        db_client.get("/v1/api-key/whoami", headers={"X-API-Key": "malformed"}).status_code == 401
    )
    assert (
        db_client.get(
            "/v1/api-key/whoami",
            headers={"X-API-Key": "whk_000000000000_" + "x" * 43},
        ).status_code
        == 401
    )


def test_api_key_routes_are_tenant_scoped(db_client) -> None:
    user_a_id, token_a = create_authenticated_user(db_client, "tenant-a@example.com")
    user_b_id, token_b = create_authenticated_user(db_client, "tenant-b@example.com")
    key_a = _create_key(db_client, token_a, "A only")
    key_b = _create_key(db_client, token_b, "B only")

    list_b = db_client.get("/v1/api-keys", headers={"Authorization": f"Bearer {token_b}"})
    assert list_b.status_code == 200
    assert [item["id"] for item in list_b.json()] == [key_b["id"]]
    assert (
        db_client.delete(
            f"/v1/api-keys/{key_a['id']}", headers={"Authorization": f"Bearer {token_b}"}
        ).status_code
        == 404
    )
    assert (
        db_client.delete(
            f"/v1/api-keys/{key_b['id']}", headers={"Authorization": f"Bearer {token_a}"}
        ).status_code
        == 404
    )

    identity_a = db_client.get("/v1/api-key/whoami", headers={"X-API-Key": key_a["key"]})
    assert identity_a.status_code == 200
    assert identity_a.json()["user_id"] == user_a_id
    identity_b = db_client.get("/v1/api-key/whoami", headers={"X-API-Key": key_b["key"]})
    assert identity_b.status_code == 200
    assert identity_b.json()["user_id"] == user_b_id


def test_inactive_user_api_key_is_rejected_without_marking_use(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "inactive-key@example.com")
    key_response = _create_key(db_client, token)
    api_key = db_session.get(ApiKey, UUID(str(key_response["id"])))
    assert api_key is not None
    owner = db_session.get(User, UUID(user_id))
    assert owner is not None
    owner.is_active = False
    db_session.commit()

    response = db_client.get(
        "/v1/api-key/whoami",
        headers={"X-API-Key": key_response["key"]},
    )
    assert response.status_code == 401
    db_session.expire(api_key)
    assert api_key.last_used_at is None
