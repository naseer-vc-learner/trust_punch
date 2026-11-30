"""Errors a service raises for rules of the business, not of HTTP.

app.core.errors turns each into the right response, so services never import
FastAPI and routers don't repeat try/except blocks:

    NotFound         404  the thing doesn't exist, or the caller can't see it
    Invalid          422  the request is well-formed but not acceptable
    Conflict         409  it clashes with the current state (a duplicate, in use)
    VersionConflict  409  someone else changed it since the caller read it
"""


class DomainError(Exception):
    status = 400
    code = "error"

    def __init__(self, detail: str = "") -> None:
        super().__init__(detail or self.__class__.__name__)
        self.detail = detail


class NotFound(DomainError):
    status = 404
    code = "not_found"

    def __init__(self, detail: str = "Not found") -> None:
        super().__init__(detail)


class Invalid(DomainError):
    status = 422
    code = "invalid"


class Conflict(DomainError):
    status = 409
    code = "conflict"


class VersionConflict(Conflict):
    code = "version_conflict"

    def __init__(
        self, detail: str = "It was changed by someone else; reload it and try again"
    ) -> None:
        super().__init__(detail)
