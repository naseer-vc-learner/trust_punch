"""The attendance maths against the shared cases (contracts/policy-cases), which
the phone runs too, and what a rule set may not say."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.policy.engine import Day, DayPunch, DayResult, Shift, evaluate
from app.modules.policy.rules import DEFAULT, Rules

CASES_DIR = Path(__file__).resolve().parents[3] / "contracts" / "policy-cases"
CASES = [
    pytest.param(case, id=f"{path.stem}: {case['name']}")
    for path in sorted(CASES_DIR.glob("*.json"))
    for case in json.loads(path.read_text())["cases"]
]


def _seconds(text: str) -> int:
    parts = [int(x) for x in text.split(":")]
    return parts[0] * 3600 + parts[1] * 60 + (parts[2] if len(parts) > 2 else 0)


def _day(data: dict[str, Any]) -> Day:
    shift = data.get("shift")
    return Day(
        punches=[
            DayPunch(
                p["type"],
                _seconds(p["at"]),
                p["site"],
                auto=p.get("auto", False),
                corrected=p.get("corrected", False),
                clock_suspect=p.get("clockSuspect", False),
            )
            for p in data["punches"]
        ],
        shift=(
            None
            if shift is None
            else Shift(_seconds(shift["start"]), _seconds(shift["end"]), shift.get("graceMinutes"))
        ),
        weekly_off=data.get("weeklyOff", False),
        holiday=data.get("holiday", False),
        now=None if data.get("now") is None else _seconds(data["now"]),
        approved_overtime_minutes=data.get("approvedOvertimeMinutes"),
    )


def _expected(data: dict[str, Any]) -> DayResult:
    def at(key: str) -> int | None:
        return None if data.get(key) is None else _seconds(data[key])

    def number(key: str) -> int:
        return data.get(key, 0)

    return DayResult(
        status=data["status"],
        first_in=at("firstIn"),
        last_out=at("lastOut"),
        worked_minutes=number("workedMinutes"),
        break_minutes=number("breakMinutes"),
        break_deducted_minutes=number("breakDeductedMinutes"),
        paid_break_minutes=number("paidBreakMinutes"),
        travel_minutes=number("travelMinutes"),
        late_minutes=number("lateMinutes"),
        early_leave_minutes=number("earlyLeaveMinutes"),
        overtime_minutes=number("overtimeMinutes"),
        payable_minutes=number("payableMinutes"),
        flags=tuple(data.get("flags", [])),
    )


def test_there_are_cases() -> None:
    assert len(CASES) >= 40  # an empty folder must not pass quietly


@pytest.mark.parametrize("case", CASES)
def test_shared_case(case: dict[str, Any]) -> None:
    rules = Rules.model_validate(case.get("rules", {}))
    assert evaluate(_day(case["day"]), rules) == _expected(case["expect"])


def test_punches_are_read_in_time_order() -> None:
    late_first = Day(
        punches=[DayPunch("checkOut", 17 * 3600), DayPunch("checkIn", 9 * 3600)],
    )
    assert evaluate(late_first, DEFAULT).worked_minutes == 480


def test_the_defaults_are_the_demo_apps() -> None:
    assert DEFAULT.model_dump() == {
        "grace_minutes": 10,
        "early_leave_grace_minutes": 0,
        "overtime": {"daily_threshold_minutes": 480, "requires_approval": True},
        "breaks": [],
        "rounding": None,
        "auto_absence": None,
        "half_day_below_minutes": None,
        "off_day_work_is_overtime": False,
    }


@pytest.mark.parametrize(
    "rules",
    [
        {"unknown": 1},
        {"grace_minutes": -1},
        {"grace_minutes": 241},
        {"grace_minutes": True},
        {"overtime": {"daily_threshold_minutes": 0}},
        {"overtime": {"daily_threshold_minutes": 1441}},
        {"overtime": {"surprise": 1}},
        {"breaks": [{"after_worked_minutes": 360, "deduct_minutes": 0}]},
        {"breaks": [{"after_worked_minutes": 1, "deduct_minutes": 5}] * 2},
        {"breaks": [{"after_worked_minutes": i, "deduct_minutes": 5} for i in range(6)]},
        {"rounding": {"unit_minutes": 0}},
        {"rounding": {"unit_minutes": 5, "mode": "sideways"}},
        {"auto_absence": {"after_minutes": 0}},
        {"half_day_below_minutes": 481},
    ],
)
def test_a_rule_set_that_makes_no_sense_is_refused(rules: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Rules.model_validate(rules)
