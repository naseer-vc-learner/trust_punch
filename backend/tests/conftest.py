import time

import pytest

from app.core.db import dispose_engines, migrate
from app.modules.auth.service import ip_limiter
from app.modules.devices.service import limiter
from app.modules.mfa import service as mfa_service


class Clock:
    """The time two-factor checks see. Moves only when a test moves it, so a
    test can log in as the same person repeatedly without ever replaying a code."""

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(mfa_service, "now_ts", c)
    return c


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own migrated database, master key and rate limits."""
    path = tmp_path / "test.db"
    monkeypatch.setenv("TRUSTPUNCH_DB", str(path))
    monkeypatch.setenv("TRUSTPUNCH_MASTER_KEY_FILE", str(tmp_path / "master.key"))
    migrate(str(path))
    limiter.reset()
    ip_limiter.reset()
    yield path
    dispose_engines()
