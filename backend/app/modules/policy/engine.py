"""The attendance maths: one person's day, judged by a rule set.

`evaluate()` is pure: no database, no clock, no time zones. The caller turns
real punches into seconds after midnight of the day (a night shift simply goes
past 86400) and says what shift and what kind of day it was.

The phone has the same maths in `lib/src/connected/policy/day_rules.dart`.
Both run the cases in `contracts/policy-cases/`, so they cannot drift apart
unnoticed: **change one, change the other, and add a case.** The default rules
give the same hours, breaks, travel, lateness, overtime and pay as the demo
app's `AttendanceStore`.

Whole seconds go in and are used for every comparison; whole minutes (rounded
down) come out.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from .rules import Rounding, Rules

PunchKind = Literal["checkIn", "breakStart", "breakEnd", "checkOut"]
Status = Literal[
    "present", "half_day", "in_progress", "absent", "pending", "weekly_off", "holiday",
    "not_scheduled",
]  # fmt: skip


@dataclass(frozen=True)
class DayPunch:
    kind: PunchKind
    at: int  # seconds after the day's midnight
    site: str = ""
    auto: bool = False
    corrected: bool = False
    clock_suspect: bool = False


@dataclass(frozen=True)
class Shift:
    start: int  # seconds after the day's midnight
    end: int
    grace_minutes: int | None = None  # None: the rule set's grace


@dataclass(frozen=True)
class Day:
    punches: Sequence[DayPunch]
    shift: Shift | None = None  # None: nobody was expected, so nobody is late
    weekly_off: bool = False
    holiday: bool = False
    # The time now, when the day is today (an open session keeps counting to
    # it). None: the day is over.
    now: int | None = None
    approved_overtime_minutes: int | None = None


@dataclass(frozen=True)
class DayResult:
    status: Status
    first_in: int | None
    last_out: int | None
    worked_minutes: int
    break_minutes: int  # breaks actually punched
    break_deducted_minutes: int  # taken off by a break rule
    paid_break_minutes: int  # punched break counted as work by a break rule
    travel_minutes: int
    late_minutes: int
    early_leave_minutes: int
    overtime_minutes: int
    payable_minutes: int
    flags: tuple[str, ...]


def _spans(punches: Sequence[DayPunch], now: int | None) -> tuple[int, int]:
    """Seconds working and seconds on break."""
    worked = breaks = 0
    state = "off"
    since = 0

    def close(at: int) -> None:
        nonlocal worked, breaks
        length = max(0, at - since)
        if state == "working":
            worked += length
        elif state == "break":
            breaks += length

    for p in punches:
        close(p.at)
        if p.kind == "breakStart":
            state = "break"
        elif p.kind == "checkOut":
            state = "off"
        else:
            state = "working"
        since = p.at
    if now is not None:
        close(now)
    return worked, breaks


def _travel(punches: Sequence[DayPunch]) -> int:
    """Time between leaving one location and checking in at another."""
    total = 0
    left: DayPunch | None = None
    for p in punches:
        if p.kind == "checkOut":
            left = p
        elif p.kind == "checkIn":
            if left is not None and left.site != p.site:
                total += p.at - left.at
            left = None
    return total


def _break_rules(rules: Rules, worked: int, taken: int) -> tuple[int, int]:
    """(seconds deducted, seconds of punched break paid back).

    A rule applies once more than its `after_worked_minutes` is worked. An
    unpaid rule deducts what is missing from the break it asks for, but never
    takes the day below the threshold (or working 6 h 05 would pay less than
    working 6 h). Several rules don't add up: the biggest one wins.
    """
    deducted = paid = 0
    for rule in rules.breaks:
        after = rule.after_worked_minutes * 60
        if worked <= after:
            continue
        length = rule.deduct_minutes * 60
        if rule.paid:
            paid = max(paid, min(taken, length))
        else:
            deducted = max(deducted, min(max(0, length - taken), worked - after))
    return deducted, paid


def _round(seconds: int, rounding: Rounding | None) -> int:
    if rounding is None:
        return seconds
    unit = rounding.unit_minutes * 60
    add = {"down": 0, "nearest": unit // 2, "up": unit - 1}[rounding.mode]
    return (seconds + add) // unit * unit


def _no_punch_status(day: Day, rules: Rules) -> Status:
    if day.holiday:
        return "holiday"
    if day.weekly_off:
        return "weekly_off"
    if day.shift is None:
        return "not_scheduled"
    if day.now is None:
        return "absent"
    after = rules.auto_absence
    if after is not None and day.now >= day.shift.start + after.after_minutes * 60:
        return "absent"
    return "pending"


def _empty(status: Status) -> DayResult:
    return DayResult(status, None, None, 0, 0, 0, 0, 0, 0, 0, 0, 0, ())


def evaluate(day: Day, rules: Rules) -> DayResult:
    punches = sorted(day.punches, key=lambda p: p.at)
    if not punches:
        return _empty(_no_punch_status(day, rules))

    first_in = next((p for p in punches if p.kind == "checkIn"), punches[0]).at
    last = punches[-1]
    last_out = last.at if last.kind == "checkOut" else None
    over = last.kind == "checkOut" or day.now is None
    off_day = day.weekly_off or day.holiday
    flags: set[str] = set()

    clocked, taken = _spans(punches, day.now)
    deducted, paid_back = _break_rules(rules, clocked, taken)
    worked = _round(clocked - deducted + paid_back, rules.rounding)

    late = early = 0
    if day.shift is not None:
        grace = day.shift.grace_minutes
        grace = rules.grace_minutes if grace is None else grace
        if first_in > day.shift.start + grace * 60:
            late = first_in - day.shift.start
            flags.add("late")
        allowed = rules.early_leave_grace_minutes * 60
        if last_out is not None and last_out < day.shift.end - allowed:
            early = day.shift.end - last_out
            flags.add("early_leave")

    threshold = rules.overtime.daily_threshold_minutes * 60
    if off_day and rules.off_day_work_is_overtime:
        base, overtime = 0, worked
    else:
        base, overtime = min(worked, threshold), max(0, worked - threshold)
    if overtime > 0:
        flags.add("overtime")
    if over and not off_day and worked < threshold:
        flags.add("short")

    payable = base
    if not rules.overtime.requires_approval:
        payable += overtime
    elif day.approved_overtime_minutes is not None:
        payable += min(overtime, day.approved_overtime_minutes * 60)

    if any(p.auto for p in punches):
        flags.add("auto_checkout")
    if any(p.corrected for p in punches):
        flags.add("corrected")
    if any(p.clock_suspect for p in punches):
        flags.add("clock_suspect")
    if day.now is None and last.kind != "checkOut":
        flags.add("missing_check_out")

    status: Status = "present"
    half = rules.half_day_below_minutes
    if not over:
        status = "in_progress"
    elif not off_day and half is not None and worked < half * 60:
        status = "half_day"

    return DayResult(
        status=status,
        first_in=first_in,
        last_out=last_out,
        worked_minutes=worked // 60,
        break_minutes=taken // 60,
        break_deducted_minutes=deducted // 60,
        paid_break_minutes=paid_back // 60,
        travel_minutes=_travel(punches) // 60,
        late_minutes=late // 60,
        early_leave_minutes=early // 60,
        overtime_minutes=overtime // 60,
        payable_minutes=payable // 60,
        flags=tuple(sorted(flags)),
    )
