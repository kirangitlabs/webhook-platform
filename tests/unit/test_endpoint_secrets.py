"""Endpoint secret encryption and authenticated-encryption tests."""

import base64
import secrets
from uuid import uuid4

import pytest
from app.core.config import Settings
from app.core.endpoint_secrets import decrypt_endpoint_secret, encrypt_endpoint_secret
from cryptography.exceptions import InvalidTag
from pydantic import SecretStr


def test_endpoint_secrets_use_randomized_authenticated_encryption(monkeypatch) -> None:
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    monkeypatch.setattr(
        "app.core.endpoint_secrets.get_settings",
        lambda: Settings(endpoint_encryption_key=SecretStr(key)),
    )
    endpoint_id = uuid4()
    raw_secret = "signing-secret-that-must-not-be-stored-in-plaintext"

    ciphertext = encrypt_endpoint_secret(raw_secret, endpoint_id)
    second_ciphertext = encrypt_endpoint_secret(raw_secret, endpoint_id)

    assert raw_secret.encode() not in ciphertext
    assert ciphertext != second_ciphertext
    assert decrypt_endpoint_secret(ciphertext, endpoint_id) == raw_secret
    with pytest.raises(InvalidTag):
        decrypt_endpoint_secret(ciphertext, uuid4())


def test_endpoint_secret_encryption_requires_dedicated_key(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.core.endpoint_secrets.get_settings",
        lambda: Settings(endpoint_encryption_key=None),
    )
    with pytest.raises(RuntimeError, match="ENDPOINT_ENCRYPTION_KEY"):
        encrypt_endpoint_secret("secret", uuid4())
