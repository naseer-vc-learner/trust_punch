"""Cursor pagination: lists are paged by the last row's sort key, not by offset,
so a page never skips or repeats rows when others are added meanwhile.

A cursor is opaque to clients: URL-safe base64 of the last row's sort values.
The API returns one more row than asked, to know whether a next page exists.
"""

import base64
import binascii
import json

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class InvalidCursor(ValueError):
    pass


def encode(*parts: str) -> str:
    raw = json.dumps(list(parts), separators=(",", ":"), ensure_ascii=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(cursor: str, parts: int) -> tuple[str, ...]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        values = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise InvalidCursor("that cursor is not valid") from None
    if (
        not isinstance(values, list)
        or len(values) != parts
        or not all(isinstance(v, str) for v in values)
    ):
        raise InvalidCursor("that cursor is not valid")
    return tuple(values)
