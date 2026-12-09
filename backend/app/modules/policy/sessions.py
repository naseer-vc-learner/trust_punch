"""Which day a punch counts for.

A punch belongs to the day its **session started**, not the calendar day it was
made on: a night worker who checks in at 22:00 and out at 06:00 worked one
shift, on the first day. (A shift is rostered the same way: on the day it starts.)

A session ends at a check-out the person made. Check-outs the phone made for
them (moving location) do not end it, so working on through midnight at another
place stays one stretch. After more than `MAX_GAP_S` with no punch the session
was abandoned (a forgotten check-out); the next punch starts a new one.

Pure: no database, no clock.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from app.core.sessions import MAX_GAP_S, state_after

from .engine import PunchKind


@dataclass(frozen=True)
class Stamp:
    """One standing punch, as the engine and the timesheets need it."""

    day: str  # the calendar day it was made on, where it was made
    at: int  # seconds after that day's midnight; after `attribute`, after its session day's
    kind: PunchKind  # checkIn | breakStart | breakEnd | checkOut
    site: str = ""
    auto: bool = False
    corrected: bool = False
    clock_suspect: bool = False
    flags: tuple[str, ...] = ()  # the server's findings on the punch
    place: str | None = None  # the company's site it was made at
    at_utc: str = ""
    punch_id: str = ""


def _seconds(day: str, at: int) -> int:
    return date.fromisoformat(day).toordinal() * 86400 + at


def attribute(stamps: Sequence[Stamp]) -> dict[str, list[Stamp]]:
    """The punches of each session day, in time order, with `at` counted from
    that day's midnight (so a night shift runs past 86400)."""
    ordered = sorted(enumerate(stamps), key=lambda p: (_seconds(p[1].day, p[1].at), p[0]))
    days: dict[str, list[Stamp]] = {}
    state, keep, last, current = "off", False, None, ""
    for _, stamp in ordered:
        moment = _seconds(stamp.day, stamp.at)
        if last is not None and moment - last > MAX_GAP_S:
            state, keep = "off", False
        if state == "off" and not keep:
            current = stamp.day
        base = date.fromisoformat(current).toordinal() * 86400
        days.setdefault(current, []).append(replace(stamp, at=moment - base))
        state = state_after(stamp.kind)
        keep = stamp.kind == "checkOut" and stamp.auto
        last = moment
    return days
