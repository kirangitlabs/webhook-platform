"""Common HTTP flows for authenticated integration tests."""

from fastapi.testclient import TestClient


def create_authenticated_user(client: TestClient, email: str) -> tuple[str, str]:
    """Register and log in a test user; return its ID and bearer token."""
    password = "integration-password-123"
    registered = client.post("/v1/auth/register", json={"email": email, "password": password})
    assert registered.status_code == 201, registered.text
    token_response = client.post("/v1/auth/login", json={"email": email, "password": password})
    assert token_response.status_code == 200, token_response.text
    return registered.json()["id"], token_response.json()["access_token"]
