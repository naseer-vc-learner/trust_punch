"""Who is asking, for whichever code needs to record it (the audit log).

app.core.http fills this in for every request, before the route runs; routes
that run in a worker thread see it too. Outside a request (the operator's
CLI) it is empty, which the audit log records as "operator".

The address is the direct connection's. Behind a reverse proxy it would be the
proxy's; trusting forwarded headers is a deployment decision made with the
proxy (plan, Day 25), never automatic, because a client can forge them.
"""

from contextvars import ContextVar, Token
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestInfo:
    ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None


_current: ContextVar[RequestInfo | None] = ContextVar("trustpunch_request_info", default=None)


def current() -> RequestInfo:
    return _current.get() or RequestInfo()


def in_request() -> bool:
    return _current.get() is not None


def set_current(info: RequestInfo | None) -> Token[RequestInfo | None]:
    """Returns a token for reset()."""
    return _current.set(info)


def reset(token: Token[RequestInfo | None]) -> None:
    _current.reset(token)
