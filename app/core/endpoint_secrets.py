"""Authenticated encryption for endpoint signing secrets."""

import base64
import binascii
import hmac
import secrets
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

_NONCE_BYTES = 12
_ASSOCIATED_DATA_PREFIX = b"webhook-platform:endpoint-secret:v1:"


def _encryption_key() -> bytes:
    """Load and validate the dedicated AES-256 key from environment settings."""
    configured = get_settings().endpoint_encryption_key
    if configured is None:
        raise RuntimeError("ENDPOINT_ENCRYPTION_KEY must be configured")
    try:
        encoded_key = configured.get_secret_value()
        key = base64.b64decode(encoded_key.encode("ascii"), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise RuntimeError("ENDPOINT_ENCRYPTION_KEY must be URL-safe base64 for 32 bytes") from None
    if len(key) != 32:
        raise RuntimeError("ENDPOINT_ENCRYPTION_KEY must be URL-safe base64 for 32 bytes")
    jwt_key = get_settings().secret_key.get_secret_value().encode("utf-8")
    if hmac.compare_digest(encoded_key.encode("utf-8"), jwt_key) or hmac.compare_digest(
        key, jwt_key
    ):
        raise RuntimeError("ENDPOINT_ENCRYPTION_KEY must be different from SECRET_KEY")
    return key


def validate_endpoint_encryption_key() -> None:
    """Fail startup early when the dedicated endpoint encryption key is missing or invalid."""
    _encryption_key()


def generate_endpoint_secret() -> str:
    """Generate a 256-bit endpoint secret using the operating system CSPRNG."""
    return secrets.token_urlsafe(32)


def encrypt_endpoint_secret(secret: str, endpoint_id: UUID) -> bytes:
    """Encrypt a signing secret as nonce + AES-GCM ciphertext and tag."""
    nonce = secrets.token_bytes(_NONCE_BYTES)
    associated_data = _ASSOCIATED_DATA_PREFIX + endpoint_id.bytes
    ciphertext = AESGCM(_encryption_key()).encrypt(nonce, secret.encode("utf-8"), associated_data)
    return nonce + ciphertext


def decrypt_endpoint_secret(encrypted: bytes, endpoint_id: UUID) -> str:
    """Decrypt a stored endpoint secret; tampering or a wrong key fails closed."""
    if len(encrypted) < _NONCE_BYTES + 16:
        raise ValueError("Encrypted endpoint secret is invalid")
    nonce, ciphertext = encrypted[:_NONCE_BYTES], encrypted[_NONCE_BYTES:]
    associated_data = _ASSOCIATED_DATA_PREFIX + endpoint_id.bytes
    return AESGCM(_encryption_key()).decrypt(nonce, ciphertext, associated_data).decode("utf-8")
