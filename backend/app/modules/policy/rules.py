"""The rule set: attendance rules as data.

Stored as JSON, checked by these models on the way in and on the way out. The
defaults are what the demo app does: 10 minutes' grace, an 8-hour day,
overtime paid only once approved, no automatic breaks and no rounding.
"""

from typing import Literal

from pydantic import Field, model_validator

from app.core.schemas import Strict

_DAY = 24 * 60


class Overtime(Strict):
    # The length of a normal day: more is overtime, less is "short".
    daily_threshold_minutes: int = Field(480, ge=1, le=_DAY)
    # True: overtime is paid only up to what a person approved.
    requires_approval: bool = True


class BreakRule(Strict):
    """Once more than `after_worked_minutes` is worked: unpaid, a break of
    `deduct_minutes` is expected and what is missing is deducted; paid, that
    much of the punched break counts as work."""

    after_worked_minutes: int = Field(ge=0, le=_DAY)
    deduct_minutes: int = Field(ge=1, le=240)
    paid: bool = False


class Rounding(Strict):
    unit_minutes: int = Field(ge=1, le=60)
    mode: Literal["nearest", "up", "down"] = "nearest"


class AutoAbsence(Strict):
    # No punch this long after the shift started: absent, without waiting for
    # the day to end.
    after_minutes: int = Field(ge=1, le=_DAY)


class Rules(Strict):
    grace_minutes: int = Field(10, ge=0, le=240)  # a shift's own grace wins
    early_leave_grace_minutes: int = Field(0, ge=0, le=240)
    overtime: Overtime = Overtime()
    breaks: list[BreakRule] = Field(default_factory=list, max_length=5)
    rounding: Rounding | None = None  # applied to the day's worked time
    auto_absence: AutoAbsence | None = None
    half_day_below_minutes: int | None = Field(None, ge=1, le=_DAY)
    # Work on a weekly off or a holiday is all overtime.
    off_day_work_is_overtime: bool = False

    @model_validator(mode="after")
    def _makes_sense(self) -> "Rules":
        half = self.half_day_below_minutes
        if half is not None and half > self.overtime.daily_threshold_minutes:
            raise ValueError("A half day cannot be longer than the normal day")
        thresholds = [b.after_worked_minutes for b in self.breaks]
        if len(set(thresholds)) != len(thresholds):
            raise ValueError("Two break rules start at the same number of minutes")
        return self


DEFAULT = Rules()
