"""Which day a punch counts for: the session it belongs to, not the calendar day."""

from app.core.sessions import MAX_GAP_S, carried, state_after
from app.modules.policy.sessions import Stamp, attribute

H = 3600


def stamp(day: str, hour: float, kind: str, **more) -> Stamp:
    return Stamp(day=day, at=int(hour * H), kind=kind, **more)


def shape(days: dict[str, list[Stamp]]) -> dict[str, list[tuple[str, float]]]:
    return {d: [(s.kind, s.at / H) for s in v] for d, v in days.items()}


class TestStates:
    def test_where_each_punch_leaves_a_person(self):
        assert [state_after(k) for k in ("checkIn", "breakStart", "breakEnd", "checkOut")] == [
            "working", "break", "working", "off",
        ]  # fmt: skip

    def test_a_session_carries_over_until_the_gap_is_too_long(self):
        assert carried("checkIn", 8 * H) == "working"
        assert carried("breakStart", 1) == "break"
        assert carried("checkOut", 1) == "off"
        assert carried(None, 1) == "off"
        assert carried("checkIn", MAX_GAP_S) == "working"
        assert carried("checkIn", MAX_GAP_S + 1) == "off"


class TestAttribution:
    def test_an_ordinary_day_stays_on_its_day(self):
        days = attribute([stamp("2027-03-01", 8, "checkIn"), stamp("2027-03-01", 16, "checkOut")])
        assert shape(days) == {"2027-03-01": [("checkIn", 8), ("checkOut", 16)]}

    def test_a_night_shift_belongs_to_the_evening_it_began(self):
        days = attribute([stamp("2027-03-01", 22, "checkIn"), stamp("2027-03-02", 6, "checkOut")])
        # The morning punch is counted from the first day's midnight: 30 h in.
        assert shape(days) == {"2027-03-01": [("checkIn", 22), ("checkOut", 30)]}

    def test_the_next_shift_after_a_night_shift_is_its_own_day(self):
        days = attribute(
            [
                stamp("2027-03-01", 22, "checkIn"),
                stamp("2027-03-02", 6, "checkOut"),
                stamp("2027-03-02", 22, "checkIn"),
                stamp("2027-03-03", 6, "checkOut"),
            ]
        )
        assert shape(days) == {
            "2027-03-01": [("checkIn", 22), ("checkOut", 30)],
            "2027-03-02": [("checkIn", 22), ("checkOut", 30)],
        }

    def test_a_forgotten_check_out_does_not_swallow_the_next_day(self):
        days = attribute([stamp("2027-03-01", 8, "checkIn"), stamp("2027-03-02", 8, "checkIn")])
        assert shape(days) == {
            "2027-03-01": [("checkIn", 8)],
            "2027-03-02": [("checkIn", 8)],
        }

    def test_exactly_the_longest_gap_still_joins_and_a_second_more_does_not(self):
        joined = attribute(
            [stamp("2027-03-01", 20, "checkIn"), Stamp("2027-03-02", 8 * H, "checkOut")]
        )  # 12 h exactly
        assert list(joined) == ["2027-03-01"]
        split = attribute(
            [stamp("2027-03-01", 20, "checkIn"), Stamp("2027-03-02", 8 * H + 1, "checkOut")]
        )  # a second more: the evening's session was abandoned
        assert list(split) == ["2027-03-01", "2027-03-02"]

    def test_the_phones_own_check_out_does_not_end_the_session(self):
        # Working on through midnight at another place: the phone closes the
        # first place and opens the second, and it is still one stretch.
        days = attribute(
            [
                stamp("2027-03-01", 20, "checkIn", site="a"),
                stamp("2027-03-01", 23.5, "checkOut", site="a", auto=True),
                stamp("2027-03-01", 23.5, "checkIn", site="b", auto=True),
                stamp("2027-03-02", 5, "checkOut", site="b"),
            ]
        )
        assert list(days) == ["2027-03-01"]
        assert days["2027-03-01"][-1].at == 29 * H

    def test_moving_site_after_midnight_stays_one_night_shift(self):
        # Working at place a from the evening; after midnight they check in at
        # place b without checking out, so the phone closes a (an automatic
        # check-out just before) and the person's own check-in follows later.
        days = attribute(
            [
                stamp("2027-03-01", 20, "checkIn", site="a"),
                stamp("2027-03-02", 0.3, "checkOut", site="a", auto=True),
                stamp("2027-03-02", 0.5, "checkIn", site="b"),
                stamp("2027-03-02", 5, "checkOut", site="b"),
            ]
        )
        assert shape(days) == {
            "2027-03-01": [("checkIn", 20), ("checkOut", 24.3), ("checkIn", 24.5), ("checkOut", 29)]
        }

    def test_a_check_out_the_person_made_does_end_it(self):
        days = attribute(
            [
                stamp("2027-03-01", 8, "checkIn"),
                stamp("2027-03-01", 16, "checkOut"),
                stamp("2027-03-02", 1, "checkIn"),
                stamp("2027-03-02", 5, "checkOut"),
            ]
        )
        assert list(days) == ["2027-03-01", "2027-03-02"]

    def test_input_order_does_not_matter_and_the_input_is_left_alone(self):
        given = [stamp("2027-03-02", 6, "checkOut"), stamp("2027-03-01", 22, "checkIn")]
        days = attribute(given)
        assert shape(days) == {"2027-03-01": [("checkIn", 22), ("checkOut", 30)]}
        assert [s.at for s in given] == [6 * H, 22 * H]

    def test_nothing_in_nothing_out(self):
        assert attribute([]) == {}
