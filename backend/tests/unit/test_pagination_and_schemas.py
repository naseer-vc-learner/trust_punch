"""Cursors and the shared field types that keep bad input out of every module."""

import base64

import pytest
from pydantic import ValidationError

from app.core import pagination
from app.core.schemas import Code, Locale, Name, Strict, TimeZone


class TestCursors:
    def test_round_trip(self):
        assert pagination.decode(pagination.encode("Alpha", "id-1"), 2) == ("Alpha", "id-1")

    def test_non_ascii_and_odd_characters_survive(self):
        parts = ("موقع", 'a"b,c\\d ✓')
        assert pagination.decode(pagination.encode(*parts), 2) == parts

    def test_a_cursor_is_url_safe(self):
        cursor = pagination.encode("???>>>", "~~~")
        assert all(c.isalnum() or c in "-_" for c in cursor)

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "!!!",
            "not base64 at all",
            base64.urlsafe_b64encode(b"not json").decode(),
            base64.urlsafe_b64encode(b'{"a": 1}').decode(),  # an object, not a list
            base64.urlsafe_b64encode(b'["only one"]').decode(),  # wrong length
            base64.urlsafe_b64encode(b'["a", 2]').decode(),  # not all text
            base64.urlsafe_b64encode(b"\xff\xfe").decode(),  # not even UTF-8
        ],
    )
    def test_anything_else_is_refused(self, bad):
        with pytest.raises(pagination.InvalidCursor):
            pagination.decode(bad, 2)

    def test_the_expected_length_is_enforced(self):
        with pytest.raises(pagination.InvalidCursor):
            pagination.decode(pagination.encode("a", "b", "c"), 2)


class Body(Strict):
    name: Name
    code: Code
    tz: TimeZone
    locale: Locale


def make(**over):
    return Body(**{"name": "Gate A", "code": "st-1", "tz": "Asia/Dubai", "locale": "EN", **over})


class TestFieldTypes:
    def test_tidy_and_normalised(self):
        body = make(name="  Gate \n\t A  ", code=" st-18319 ", locale=" En-AE ")
        assert (body.name, body.code, body.locale) == ("Gate A", "ST-18319", "en-ae")

    @pytest.mark.parametrize("name", ["", "   ", "x" * 101, "bell\x07", "nul\x00", "del\x7f"])
    def test_bad_names(self, name):
        with pytest.raises(ValidationError):
            make(name=name)

    @pytest.mark.parametrize("name", ["موقع البوابة", "門", "Zoë's Yard", "Gate #4 (north)"])
    def test_names_in_any_language(self, name):
        assert make(name=name).name == name

    @pytest.mark.parametrize("code", ["", "-x", ".x", "a b", "a/b", "é", "x" * 33, "a;b"])
    def test_bad_codes(self, code):
        with pytest.raises(ValidationError):
            make(code=code)

    @pytest.mark.parametrize("tz", ["", "Mars/Base", "../etc/passwd", "UTC\x00", "x" * 65])
    def test_bad_time_zones(self, tz):
        with pytest.raises(ValidationError):
            make(tz=tz)

    @pytest.mark.parametrize("locale", ["", "e", "english", "en_AE", "en-", "12"])
    def test_bad_locales(self, locale):
        with pytest.raises(ValidationError):
            make(locale=locale)

    def test_unknown_fields_and_non_text_are_refused(self):
        with pytest.raises(ValidationError):
            make(extra=1)
        with pytest.raises(ValidationError):
            make(name=5)
