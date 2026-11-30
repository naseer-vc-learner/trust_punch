"""Who made a change, in the shape the audit log wants."""

from dataclasses import dataclass
from typing import TypedDict


class Actor(TypedDict):
    """The keyword arguments `audit.record` takes for who did it."""

    actor_user_id: str | None
    actor_label: str | None


@dataclass(frozen=True)
class By:
    """A signed-in person (`user_id` + their username) or the operator at the
    server's own terminal (no user id, label "operator")."""

    user_id: str | None
    label: str | None

    def audit(self) -> Actor:
        return {"actor_user_id": self.user_id, "actor_label": self.label}


OPERATOR = By(None, "operator")
