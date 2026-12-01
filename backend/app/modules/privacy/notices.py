"""The wording people agree to, and its version.

The server owns this text so that "which wording did they agree to" has one
answer. The app shows exactly this and sends back the version it showed; if the
wording changed in between, the server refuses with `notice_changed` and the app
shows the new text. Change the wording only together with a new `version`.

THIS IS A DRAFT for a pilot. Before real people's data is collected the wording
must be reviewed by whoever is responsible for privacy law where the company
operates (plan: DPIA, Day 24).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Notice:
    kind: str
    version: str
    title: str
    text: str


NOTICES: dict[str, Notice] = {
    "face": Notice(
        kind="face",
        version="2026-12-01",
        title="Face recognition at work",
        text=(
            "To make sure it is really you when you check in and out, TrustPunch "
            "recognises your face.\n\n"
            "What is kept: when you enrol, the app takes a few photos of your face "
            "and turns each into a list of numbers (a face template). The photos "
            "are not sent to the server. The templates are stored encrypted. While "
            "you work, a small picture is also saved on your phone with each punch "
            "as evidence.\n\n"
            "Who can see it: nobody can read your templates in the app. Your "
            "manager can see that you are enrolled, not the numbers.\n\n"
            "How long: until you leave the company or you withdraw. Then the "
            "templates are deleted.\n\n"
            "Your choice: you can withdraw at any time in Profile. Your templates "
            "are deleted and you will not be able to punch with your face; your "
            "manager will arrange another way."
        ),
    ),
    "location": Notice(
        kind="location",
        version="2026-12-01",
        title="Location when you punch",
        text=(
            "To confirm you are at your work site, the app reads your phone's "
            "location at the moment you punch in or out. It does not follow you "
            "before or after, and not in the background.\n\n"
            "What is kept: the position and its accuracy, and how far it is from "
            "the site, are saved with that punch.\n\n"
            "Who can see it: your manager and the people who check attendance for "
            "your site.\n\n"
            "Your choice: you can withdraw at any time in Profile. Without it the "
            "app cannot confirm where you punched, and your manager will arrange "
            "another way."
        ),
    ),
}
