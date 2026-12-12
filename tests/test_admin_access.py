"""Admin routes are limited to usernames listed in ADMIN_USERNAMES."""

import pytest
from fastapi import HTTPException

from app.api.main import app
from app.core.security import require_admin
from app.db.models import User


def test_nobody_is_admin_by_default(monkeypatch):
    monkeypatch.delenv("ADMIN_USERNAMES", raising=False)
    with pytest.raises(HTTPException) as exc:
        require_admin(User(username="alice"))
    assert exc.value.status_code == 403


def test_only_listed_usernames_are_admins(monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAMES", "alice, bob")
    assert require_admin(User(username="bob")).username == "bob"
    for name in ("mallory", "Alice", "ali"):
        with pytest.raises(HTTPException):
            require_admin(User(username=name))


def test_every_admin_route_requires_admin():
    routes = [r for r in app.routes if r.path.startswith("/admin")]
    assert routes
    for route in routes:
        assert require_admin in [d.call for d in route.dependant.dependencies]
