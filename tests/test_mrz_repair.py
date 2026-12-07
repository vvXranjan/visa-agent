"""The strip repair must fix common misreads and, above all, never invent a passport."""
import random
from datetime import date, timedelta

from visa_agent import samples
from visa_agent.collection.mrz import MRZError, parse_td3
from visa_agent.collection.mrz_repair import repair_line2
from visa_agent.collection.passport import parse_with_repair

T = date(2026, 12, 8)


def test_real_tesseract_misreads():
    # Wide M read as NM / NB, and B for 3: from the vision benchmark's tesseract runs.
    r = repair_line2("P<INDVERMA<<NEHA<<<<<<<<<<<<<<<<<<<<<<<<<<<<", "P1318609<5IND6204213NMB410163<<<<<<<<<<<<<<<2", T)
    assert r and r.passport_number == "P1318609" and r.expiry_date == date(2034, 10, 16)
    r = repair_line2("P<INDRAO<<ROHAN<<<<<<<<<<<<<<<<<<<<<<<<<<<<<", "M4323194<81ND8808110NB512089<<<<<<<<<<<<<<<4", T)
    assert r and r.passport_number == "M4323194" and r.expiry_date == date(2035, 12, 8)


def test_two_readings_pass_so_refuse():
    # B could be 8 or 3 and both pass every check digit; only "a passport lasts 10 years" decides.
    # Without today's date limit both would survive, and then we must refuse.
    l1 = "P<INDVERMA<<NEHA<<<<<<<<<<<<<<<<<<<<<<<<<<<<"
    assert repair_line2(l1, "P1318609<5IND6204213MB410163<<<<<<<<<<<<<<<2", date(2080, 1, 1)) is None


def test_a_digit_is_never_swapped_for_another_digit():
    l1, l2 = samples.mrz_lines("SHARMA", "RAHUL", "Z1234567", date(1990, 5, 17), date(2031, 3, 2))
    bad = l2[:14] + ("8" if l2[14] != "8" else "3") + l2[15:]       # one wrong digit in the birth date
    assert repair_line2(l1, bad, T) is None
    try:
        assert not parse_with_repair(l1, bad, T).valid
    except MRZError:
        pass


def test_first_letter_is_kept_as_read():
    # D and N score the same in check digits: never pick the number's first letter for the customer.
    l1, l2 = samples.mrz_lines("SHARMA", "RAHUL", "D6937941", date(1967, 10, 27), date(2035, 12, 25))
    assert repair_line2(l1, "N" + l2, T) is None


LOOK = {"8": "B", "0": "O", "1": "I", "5": "S", "2": "Z", "6": "G", "M": "NM", "3": "B"}
SIM = {"3": "8", "8": "3", "5": "6", "6": "5", "1": "7", "7": "1", "0": "8"}


def _corrupt(l2, rng):
    s = list(l2)
    for _ in range(rng.choice([1, 1, 2, 2, 3])):
        kind, i = rng.choice(["look", "sim", "anydigit", "insert", "double"]), rng.randrange(len(s))
        if kind == "look" and s[i] in LOOK:
            s[i] = LOOK[s[i]]
        elif kind == "sim" and s[i] in SIM:
            s[i] = SIM[s[i]]
        elif kind == "anydigit" and s[i].isdigit():
            s[i] = rng.choice("0123456789")
        elif kind == "insert":
            s.insert(i, rng.choice("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ<"))
        elif kind == "double":
            s.insert(i, s[i])
    return "".join(s)


def test_simulated_misreads_rarely_accepted_wrongly():
    """1,500 strips with 1-3 OCR-style errors. Some wrong readings are impossible to catch (two errors
    that cancel in the check digits); the repair must not add more than a couple on top of those.
    Before the uniqueness rule, the old code accepted ~3% of these wrongly."""
    rng = random.Random(1)
    correct = wrong = as_read_wrong = total = 0
    for _ in range(1500):
        num = rng.choice("ABCDEFGHJKLMNPRSTUVWZ") + "".join(rng.choice("0123456789") for _ in range(7))
        dob = date(rng.randint(1955, 2012), rng.randint(1, 12), rng.randint(1, 28))
        exp = T + timedelta(days=rng.randint(300, 3500))
        l1, l2 = samples.mrz_lines("SHARMA", "RAHUL", num, dob, exp, sex=rng.choice("MF"))
        bad = _corrupt(l2, rng)
        if bad == l2:
            continue
        total += 1
        try:
            r = parse_with_repair(l1, bad, today=T)
        except MRZError:
            continue
        if not r.valid:
            continue
        if (r.passport_number, r.birth_date, r.expiry_date) == (num, dob, exp):
            correct += 1
        else:
            wrong += 1
            try:
                as_read_wrong += len(bad) == 44 and parse_td3(l1, bad, today=T).valid
            except MRZError:
                pass
    assert wrong - as_read_wrong <= 2, (wrong, as_read_wrong)
    assert wrong / total < 0.01
    assert correct / total > 0.25
