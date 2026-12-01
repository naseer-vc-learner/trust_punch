"""Base models and field types shared by every module's request and response bodies."""

import re
from datetime import date, datetime
from typing import Annotated, Any, Generic, TypeVar, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NaiveDatetime,
    StringConstraints,
    model_validator,
)

T = TypeVar("T")


def _mentions(annotation: Any, *kinds: type) -> bool:
    return annotation in kinds or any(_mentions(a, *kinds) for a in get_args(annotation))


class Strict(BaseModel):
    """Unknown fields are refused, and so are NaN/Infinity in numbers. Python would
    let JSON `true` pass as the number 1 and a number pass as a moment in time
    (a Unix timestamp); the API accepts neither."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def _no_stray_types(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for name, field in cls.model_fields.items():
            key = field.alias or name
            value = data.get(key)
            note = None
            if isinstance(value, bool) and not _mentions(field.annotation, bool):
                note = "true/false is not valid here"
            elif (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and _mentions(field.annotation, datetime, date, AwareDatetime, NaiveDatetime)
                and not _mentions(field.annotation, int, float)
            ):
                note = "a date or time is written as text, not a number"
            if note:
                raise ValueError(f"{key}: {note}")
        return data


class Page(BaseModel, Generic[T]):
    """One page of a list; pass `nextCursor` back as `cursor` for the next."""

    items: list[T]
    nextCursor: str | None = None


def _tidy(value: Any) -> Any:
    """Folds runs of whitespace (newlines and tabs included) into single spaces."""
    return " ".join(value.split()) if isinstance(value, str) else value


def _upper(value: Any) -> Any:
    return value.strip().upper() if isinstance(value, str) else value


def _lower(value: Any) -> Any:
    return value.strip().lower() if isinstance(value, str) else value


def _phone(value: Any) -> Any:
    """Keeps a leading + and the digits: "+971 50-123 4567" -> "+971501234567"."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not re.fullmatch(r"\+?[0-9 ()\-.]{6,24}", text):
        return text  # the pattern below refuses it with the usual message
    return ("+" if text.startswith("+") else "") + "".join(c for c in text if c.isdigit())


def _day(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("not a real date; use YYYY-MM-DD") from None


def _timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("not a known time zone, e.g. Asia/Dubai") from None
    return value


# A display name: one line, no control characters, any language.
Name = Annotated[
    str,
    BeforeValidator(_tidy),
    StringConstraints(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"),
]
# A short identifier people type and print: letters, digits, . _ - (upper-cased).
Code = Annotated[
    str,
    BeforeValidator(_upper),
    StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9._-]{0,31}$"),
]
# A free-text line such as an address.
Line = Annotated[
    str,
    BeforeValidator(_tidy),
    StringConstraints(max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$"),
]
# A BCP 47 style language tag, e.g. "en", "ar", "en-AE".
Locale = Annotated[
    str,
    BeforeValidator(_lower),
    StringConstraints(pattern=r"^[a-z]{2,3}(-[a-z]{2,4})?$"),
]
TimeZone = Annotated[str, StringConstraints(max_length=64), AfterValidator(_timezone)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
# A phone number, stored as an optional + and digits only (7-15 digits, as E.164).
Phone = Annotated[
    str,
    BeforeValidator(_phone),
    StringConstraints(pattern=r"^\+?[0-9]{7,15}$"),
]
# A calendar day, YYYY-MM-DD, that really exists.
Day = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(_day)]
# A time of day, 24-hour HH:MM.
TimeOfDay = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
# Days of the week as ISO numbers (1 = Monday ... 7 = Sunday), each at most once.
Weekdays = Annotated[list[Annotated[int, Field(ge=1, le=7)]], Field(min_length=1, max_length=7)]
