"""When a stretch of work is one stretch: the rule that joins a night shift.

A session runs from a person's first punch to their check-out. Punches after
midnight belong to the session, and so to the day it started, as long as no more
than `MAX_GAP_S` passes between two punches. Past that the session was simply
abandoned (a forgotten check-out) and the next punch starts a new one.

Everything that needs to know whether a session is still open uses these two
names: the day flags the attendance module sets on upload, and the timesheets.
"""

MAX_GAP_S = 12 * 3600

OPENING = ("checkIn", "breakEnd")  # leave the person working
ON_BREAK = "breakStart"


def state_after(kind: str) -> str:
    """off, working or break: where one punch leaves a person."""
    if kind in OPENING:
        return "working"
    if kind == ON_BREAK:
        return "break"
    return "off"


def carried(previous_kind: str | None, gap_s: float) -> str:
    """The state a person is in when a punch arrives [gap_s] seconds after
    their previous one, which was [previous_kind]."""
    if previous_kind is None or gap_s > MAX_GAP_S:
        return "off"
    return state_after(previous_kind)
