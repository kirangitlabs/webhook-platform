"""Database-free checks for authentication service behavior."""

from unittest.mock import MagicMock, patch

import pytest
from app.services.auth import InvalidCredentialsError, login_user


def test_unknown_login_runs_dummy_argon_verification() -> None:
    db = MagicMock()
    db.scalar.return_value = None
    with patch("app.services.auth.verify_dummy_password") as dummy_verify:
        with pytest.raises(InvalidCredentialsError):
            login_user(db, "unknown@example.com", "submitted-password")
    dummy_verify.assert_called_once_with("submitted-password")
