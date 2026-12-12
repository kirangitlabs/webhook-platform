"""PostgreSQL-backed tenant-owned endpoint management tests."""

from uuid import UUID

from app.core.endpoint_secrets import decrypt_endpoint_secret
from app.models.endpoint import Endpoint

from tests.integration.helpers import create_authenticated_user


def _create_endpoint(client, token: str, **values):
    request = {"url": "https://hooks.example.com/receive", **values}
    response = client.post(
        "/v1/endpoints", json=request, headers={"Authorization": f"Bearer {token}"}
    )
    return response


def test_endpoint_crud_secret_is_one_time_and_encrypted(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "endpoint-owner@example.com")
    created = _create_endpoint(
        db_client,
        token,
        name="billing",
        description="billing notifications",
        event_types=["invoice.created"],
    )
    assert created.status_code == 201, created.text
    body = created.json()
    secret = body["signing_secret"]
    endpoint_id = UUID(body["id"])
    endpoint = db_session.get(Endpoint, endpoint_id)
    assert endpoint is not None
    assert endpoint.user_id == UUID(user_id)
    assert endpoint.signing_secret_encrypted != secret.encode()
    assert secret.encode() not in endpoint.signing_secret_encrypted
    assert decrypt_endpoint_secret(endpoint.signing_secret_encrypted, endpoint_id) == secret

    listed = db_client.get("/v1/endpoints", headers={"Authorization": f"Bearer {token}"})
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert "signing_secret" not in listed.json()[0]
    assert "signing_secret_encrypted" not in listed.json()[0]

    retrieved = db_client.get(
        f"/v1/endpoints/{endpoint_id}", headers={"Authorization": f"Bearer {token}"}
    )
    assert retrieved.status_code == 200
    assert "signing_secret" not in retrieved.json()

    updated = db_client.patch(
        f"/v1/endpoints/{endpoint_id}",
        json={"name": "billing v2", "url": "https://hooks.example.com/v2"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "billing v2"
    assert "signing_secret" not in updated.json()

    deleted = db_client.delete(
        f"/v1/endpoints/{endpoint_id}", headers={"Authorization": f"Bearer {token}"}
    )
    assert deleted.status_code == 204
    db_session.expire(endpoint)
    assert endpoint.is_active is False
    assert (
        db_client.get(
            f"/v1/endpoints/{endpoint_id}", headers={"Authorization": f"Bearer {token}"}
        ).json()["is_active"]
        is False
    )


def test_endpoint_tenant_isolation_and_validation(db_client) -> None:
    _user_a, token_a = create_authenticated_user(db_client, "endpoint-a@example.com")
    _user_b, token_b = create_authenticated_user(db_client, "endpoint-b@example.com")
    created = _create_endpoint(db_client, token_a)
    endpoint_id = created.json()["id"]

    assert (
        db_client.get("/v1/endpoints", headers={"Authorization": f"Bearer {token_b}"}).json() == []
    )
    for method, path, kwargs in (
        (db_client.get, f"/v1/endpoints/{endpoint_id}", {}),
        (db_client.patch, f"/v1/endpoints/{endpoint_id}", {"json": {"name": "steal"}}),
        (db_client.delete, f"/v1/endpoints/{endpoint_id}", {}),
    ):
        response = method(path, headers={"Authorization": f"Bearer {token_b}"}, **kwargs)
        assert response.status_code == 404

    assert _create_endpoint(db_client, token_a, url="ftp://hooks.example.com").status_code == 422
    assert _create_endpoint(db_client, token_a, url="http://127.0.0.1/hook").status_code == 422
    assert (
        db_client.patch(
            f"/v1/endpoints/{endpoint_id}",
            json={"url": None},
            headers={"Authorization": f"Bearer {token_a}"},
        ).status_code
        == 422
    )
    assert (
        db_client.post("/v1/endpoints", json={"url": "https://hooks.example.com"}).status_code
        == 401
    )
    assert (
        db_client.post(
            "/v1/endpoints",
            json={"url": "https://hooks.example.com", "signing_secret": "forged"},
            headers={"Authorization": f"Bearer {token_a}"},
        ).status_code
        == 422
    )
