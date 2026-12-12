"""Request schema validation tests."""

import pytest
from app.schemas.auth import LoginRequest, RegisterRequest
from pydantic import ValidationError


def test_register_normalizes_email_and_accepts_long_password() -> None:
    request = RegisterRequest(email="  Person@Example.COM ", password="long-enough-password")
    assert request.email == "person@example.com"


@pytest.mark.parametrize("email", ["", "missing-at.example.com", "a@localhost", "bad @example.com"])
def test_invalid_email_is_rejected(email: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(email=email, password="long-enough-password")


def test_short_registration_password_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(email="user@example.com", password="short")


def test_login_email_is_normalized() -> None:
    assert LoginRequest(email="USER@example.com", password="password").email == "user@example.com"
