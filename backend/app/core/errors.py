"""Every error leaves the server as RFC 9457 problem details:

    {"type": "about:blank", "title": "Forbidden", "status": 403,
     "detail": "This phone is blocked", "requestId": "..."}

`detail` is always a human-readable string (the phone shows it as-is).
Some refusals add a stable `code` the app can act on without parsing text,
e.g. "mfa_setup_required" or "mfa_step_up_required" (see ApiError).
Validation errors add `errors`: where and what, never the rejected value
itself, which could be someone's personal data. Unexpected failures return a
bare 500 with the request id, never a stack trace.
"""

import logging
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .access import methods_at
from .domain import DomainError

PROBLEM_JSON = "application/problem+json"

log = logging.getLogger("trustpunch.errors")


def problem(
    status: int,
    detail: str,
    request: Request | None = None,
    headers: Mapping[str, str] | None = None,
    **extra: object,
) -> JSONResponse:
    try:
        title = HTTPStatus(status).phrase
    except ValueError:
        title = "Error"
    body: dict[str, object] = {
        "type": "about:blank",
        "title": title,
        "status": status,
        "detail": detail,
    }
    if request is not None and getattr(request.state, "request_id", None):
        body["requestId"] = request.state.request_id
    body.update(extra)
    return JSONResponse(body, status_code=status, headers=headers, media_type=PROBLEM_JSON)


class ApiError(Exception):
    """A refusal with a machine-readable `code` alongside the human `detail`."""

    def __init__(
        self,
        status: int,
        detail: str,
        code: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.code = code
        self.headers = headers


def _api_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApiError):
        return _unexpected(request, exc)
    return problem(exc.status, exc.detail, request, headers=exc.headers, code=exc.code)


def _domain_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, DomainError):
        return _unexpected(request, exc)
    return problem(exc.status, exc.detail, request, code=exc.code)


def _http_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return _unexpected(request, exc)
    detail = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
    headers = exc.headers
    if exc.status_code == 405:
        allowed = methods_at(request.app, request.url.path)
        if allowed:
            headers = {**(headers or {}), "Allow": ", ".join(allowed)}
    return problem(exc.status_code, detail, request, headers=headers)


def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return _unexpected(request, exc)
    errors = [
        {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
        for e in exc.errors()
    ]
    return problem(422, "The request is not valid", request, errors=errors)


def _unexpected(request: Request, exc: Exception) -> JSONResponse:
    log.error(
        "unhandled error",
        exc_info=exc,
        extra={"request_id": getattr(request.state, "request_id", None)},
    )
    return problem(500, "Something went wrong on the server", request)


def install(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unexpected)


# What any operation may answer besides its own success, all as problem details.
# Declared once here so the API description says what the server really does
# (and so API fuzzers stop reporting every refusal as "undocumented").
_REFUSALS = {
    "400": "The request could not be understood",
    "401": "Not signed in, or the sign-in or device token is no longer valid",
    "403": "Signed in, but not allowed to do this",
    "404": "Not found, or not in this person's company or scope",
    "409": "Cannot be done in the current state",
    "422": "The request is not valid",
    "429": "Too many attempts; wait and try again",
}
_BODY_METHODS = {"post", "put", "patch"}

PROBLEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Problem",
    "description": "RFC 9457 problem details. `detail` is always readable text.",
    "required": ["type", "title", "status", "detail"],
    "properties": {
        "type": {"type": "string"},
        "title": {"type": "string"},
        "status": {"type": "integer"},
        "detail": {"type": "string"},
        "requestId": {"type": "string"},
        "code": {"type": "string", "description": "Stable machine-readable reason, if any"},
        "errors": {
            "type": "array",
            "description": "Validation only: where and what, never the rejected value",
            "items": {
                "type": "object",
                "properties": {
                    "loc": {"type": "array", "items": {}},
                    "msg": {"type": "string"},
                    "type": {"type": "string"},
                },
            },
        },
    },
}


def document(app: FastAPI) -> None:
    """Makes the API description list the refusals every operation can give."""

    def build() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title, version=app.version, routes=app.routes, description=app.description
        )
        schema.setdefault("components", {}).setdefault("schemas", {})["Problem"] = PROBLEM_SCHEMA
        schema["components"]["schemas"].pop("HTTPValidationError", None)
        schema["components"]["schemas"].pop("ValidationError", None)
        body = {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}}
        for operations in schema["paths"].values():
            for method, operation in operations.items():
                responses = operation.setdefault("responses", {})
                wanted = dict(_REFUSALS)
                if method in _BODY_METHODS:
                    wanted["413"] = "The request is too large"
                for code, description in wanted.items():
                    if code == "422":  # FastAPI's own entry describes a shape we don't send
                        responses.pop("422", None)
                    if code not in responses:
                        responses[code] = {"description": description, "content": body}
        app.openapi_schema = schema
        return schema

    app.openapi = build  # type: ignore[method-assign]
