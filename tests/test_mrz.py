from datetime import date

import pytest

from visa_agent.collection.mrz import MRZError, check_digit, parse_td3

# ICAO 9303 specimen
L1 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<"
L2 = "L898902C36UTO7408122F1204159ZE184226B<<<<<10"


def test_check_digit():
    assert check_digit("L898902C3") == "6"
    assert check_digit("740812") == "2"


def test_parse_icao_specimen():
    r = parse_td3(L1, L2, today=date(2026, 12, 6))
    assert r.surname == "ERIKSSON"
    assert r.given_names == "ANNA MARIA"
    assert r.passport_number == "L898902C3"
    assert r.nationality == "UTO"
    assert r.birth_date == date(1974, 8, 12)
    assert r.expiry_date == date(2012, 4, 15)
    assert r.sex == "F"
    assert r.valid, r.checks


def test_tampered_number_fails_check():
    bad = "L898902C46UTO7408122F1204159ZE184226B<<<<<10"
    r = parse_td3(L1, bad, today=date(2026, 12, 6))
    assert not r.checks["passport_number"]
    assert not r.valid


def test_wrong_length_rejected():
    with pytest.raises(MRZError):
        parse_td3(L1[:-1], L2)
