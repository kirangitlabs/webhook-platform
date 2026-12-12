"""Database-free API key format and digest tests."""

import hashlib

from app.services.api_keys import hash_api_key, parse_api_key


def test_generated_format_parses_prefix_and_secret() -> None:
    key = "whk_0123456789ab_" + "a" * 43
    assert parse_api_key(key) == ("0123456789ab", "a" * 43)


def test_malformed_api_keys_are_rejected() -> None:
    for key in ("", "whk_abc_secret", "whk_0123456789ab_short", "api_key_value"):
        assert parse_api_key(key) is None


def test_api_key_digest_is_sha256_of_full_key() -> None:
    key = "whk_0123456789ab_" + "b" * 43
    assert hash_api_key(key) == hashlib.sha256(key.encode()).hexdigest()
