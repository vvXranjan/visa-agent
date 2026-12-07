from datetime import date

import pytest

from visa_agent.conversation import parsers as P

T = date(2026, 12, 6)


@pytest.mark.parametrize("text,expected", [
    ("France 3, Switzerland 5, Dubai 2", [("FR", 3), ("CH", 5), ("AE", 2)]),
    ("Paris 2 nights and Berlin 3 nights then Rome 4", [("FR", 2), ("DE", 3), ("IT", 4)]),
    ("london 1 week", [("GB", 7)]),
    ("Japan 6", [("JP", 6)]),
])
def test_parse_stops(text, expected):
    assert P.parse_stops(text) == expected


@pytest.mark.parametrize("text", ["Europe 10", "France", "somewhere 3"])
def test_parse_stops_rejects_unclear(text):
    assert P.parse_stops(text) is None


@pytest.mark.parametrize("text,expected", [
    ("10 May to 24 May 2027", [date(2027, 5, 10), date(2027, 5, 24)]),
    ("2027-05-10 to 2027-05-24", [date(2027, 5, 10), date(2027, 5, 24)]),
    ("10/05/2027 - 24/05/2027", [date(2027, 5, 10), date(2027, 5, 24)]),
    ("May 10 to May 24", [date(2027, 5, 10), date(2027, 5, 24)]),
    ("20 Dec to 5 Jan", [date(2026, 12, 20), date(2027, 1, 5)]),
    ("12th March 2027 till 20th March 2027", [date(2027, 3, 12), date(2027, 3, 20)]),
])
def test_parse_dates(text, expected):
    assert P.parse_dates(text, T) == expected


def test_yes_no_and_choice():
    assert P.parse_yes_no("Yes") is True
    assert P.parse_yes_no("nahi") is False
    assert P.parse_yes_no("maybe") is None
    opts = [("a", ["apple"]), ("b", ["banana"])]
    assert P.parse_choice("2", opts) == "b"
    assert P.parse_choice("I like apples", opts) == "a"
    assert P.parse_choice("9", opts) is None


def test_hindi_detection():
    assert P.detect_hindi("मैं पेरिस जा रहा हूँ")
    assert not P.detect_hindi("Paris 3")
