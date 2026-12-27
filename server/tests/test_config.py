"""The server must not start with a missing or short signing secret."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize("secret", [None, "", "too-short"])
def test_jwt_secret_is_required(monkeypatch, secret):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    if secret is not None:
        monkeypatch.setenv("JWT_SECRET", secret)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
