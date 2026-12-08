import io
from datetime import date

import pytest
from PIL import Image, ImageDraw

from visa_agent.collection.bank import check_bank_statement
from visa_agent.collection.checks import DocStatus, names_match
from visa_agent.collection.passport import check_passport, find_mrz_lines
from visa_agent.collection.photo import check_photo
from visa_agent.collection.store import DocumentStore
from visa_agent.conversation.flow import DiscoveryChat

from visa_agent.collection.mrz import check_digit

T = date(2026, 12, 6)
L1 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<"
L2 = "L898902C36UTO7408122F1204159ZE184226B<<<<<10"


def make_mrz(surname, given, number, nat, dob, sex, expiry):
    l1 = f"P<{nat}{surname}<<{given.replace(' ', '<')}".ljust(44, "<")[:44]
    num = number.ljust(9, "<")
    personal = "<" * 14
    body = num + check_digit(num) + nat + dob + check_digit(dob) + sex + expiry + check_digit(expiry) + personal + "<"
    composite = body[0:10] + body[13:20] + body[21:43]
    return l1, body + check_digit(composite)


IN1, IN2 = make_mrz("SHARMA", "RAHUL KUMAR", "Z1234567", "IND", "960315", "M", "290309")


def png(w, h, bg=(250, 250, 250), face=True) -> bytes:
    img = Image.new("RGB", (w, h), bg)
    if face:
        d = ImageDraw.Draw(img)
        d.ellipse((w * .3, h * .2, w * .7, h * .7), fill=(200, 160, 130))
        d.rectangle((w * .15, h * .75, w * .85, h), fill=(40, 40, 80))
    buf = io.BytesIO(); img.save(buf, "PNG"); return buf.getvalue()


def pdf(lines: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=A4); y = 800
    for line in lines:
        c.drawString(40, y, line); y -= 18
    c.save(); return buf.getvalue()


STATEMENT = [
    "HDFC Bank - Account Statement",
    "Account Holder Name: RAHUL KUMAR SHARMA",
    "Statement Period: 01/06/2026 to 30/11/2026",
    "01/11/2026  Salary credit  85,000.00",
    "Closing Balance: INR 4,20,000.00",
]


# ---------- unit checks ----------

def test_names_match():
    assert names_match("ANNA MARIA ERIKSSON", "Mrs Anna Maria Eriksson")
    assert names_match("ERIKSSON ANNA MARIA", "Anna Eriksson")          # middle name missing
    assert not names_match("Anna Eriksson", "Rahul Sharma")


def test_photo_good():
    assert check_photo(png(600, 771)).status == DocStatus.OK


def test_photo_wrong_shape_and_small():
    r = check_photo(png(400, 400))
    assert r.status == DocStatus.PROBLEM
    assert any("shape" in m for m in r.messages) and any("too small" in m for m in r.messages)


def test_photo_dark_background():
    r = check_photo(png(600, 771, bg=(60, 60, 60)))
    assert r.status == DocStatus.WARN and "dark" in r.messages[0]


def test_photo_not_an_image():
    assert check_photo(b"hello").status == DocStatus.PROBLEM


def test_find_mrz_in_noisy_text():
    text = f"REPUBLIC OF UTOPIA\nPASSPORT\n{L1[:20]} {L1[20:]}\n{L2}\n"
    assert find_mrz_lines(text) == (L1, L2)


def test_mrz_pasted_on_one_line():
    assert find_mrz_lines(IN1 + " " + IN2)[0] == IN1


def test_mrz_repair_extra_character():
    broken = IN2[:9] + "1" + IN2[9:]          # OCR added a '1'
    r = check_passport(text=f"{IN1}\n{broken}", today=T)
    assert r.fields["passport_number"] == "Z1234567" and r.status == DocStatus.OK


def test_passport_text_ok_but_not_indian():
    r = check_passport(text=f"{L1}\n{L2}", today=T)
    assert r.fields["surname"] == "ERIKSSON"
    assert r.status == DocStatus.WARN   # UTO, not IND


def test_passport_expiry_blocks():
    r = check_passport(text=f"{L1}\n{L2}", needed_until=date(2027, 8, 1), today=T)
    assert r.status == DocStatus.PROBLEM


def test_passport_unreadable():
    assert check_passport(text="blurry nothing", today=T).status == DocStatus.WARN


def test_bank_statement_read():
    r = check_bank_statement(pdf(STATEMENT), today=T, passport_name="Rahul Kumar Sharma", trip_nights=10, per_day_inr=6000)
    assert r.status == DocStatus.OK, r.messages
    assert r.fields["closing_balance_inr"] == 420000
    assert r.fields["holder"] == "RAHUL KUMAR SHARMA"


def test_bank_statement_low_balance_and_old():
    lines = STATEMENT[:2] + ["Statement Period: 01/03/2026 to 31/08/2026", "Closing Balance: 30,000.00"]
    r = check_bank_statement(pdf(lines), today=T, passport_name="Rahul Kumar Sharma", trip_nights=10, per_day_inr=6000)
    assert r.status == DocStatus.WARN
    text = " ".join(r.messages)
    assert "recent" in text and "sponsor" in text


def test_bank_statement_name_mismatch():
    r = check_bank_statement(pdf(STATEMENT), today=T, passport_name="Priya Verma")
    assert r.status == DocStatus.WARN and "does not match" in r.messages[0]


def test_store_encrypts(tmp_path):
    store = DocumentStore(tmp_path)
    meta = store.put("case1", "passport", "p.png", b"secret-bytes")
    raw = (tmp_path / meta["path"]).read_bytes()
    assert b"secret-bytes" not in raw
    assert store.get(meta["path"]) == b"secret-bytes"
    assert store.delete_case("case1") == 1


# ---------- full chat ----------

def _plan(chat, uid):
    for m in ["hi", "France 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "0", "no"]:
        chat.handle(uid, m, today=T)


@pytest.fixture()
def chat(brain, tmp_path):
    return DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))


def test_collection_flow(chat):
    _plan(chat, "c1")
    assert "Reply AGREE" in chat.handle("c1", "START", today=T)[0]
    r = chat.handle("c1", "AGREE", today=T)
    assert "send 9 documents" in r[0] and "prepare the visa application form and cover letter for you" in r[0]
    assert "Document 1 of 9: *Passport" in r[1]

    r = chat.handle("c1", f"{IN1}\n{IN2}", today=T)             # typed MRZ
    assert "Rahul Kumar Sharma" in r[0] and "Document 2 of 9: *Photo" in r[1]

    r = chat.handle_file("c1", "me.png", png(600, 771), today=T)
    assert "Looks good" in r[0] and "Bank statement" in r[1]

    r = chat.handle_file("c1", "stmt.pdf", pdf(STATEMENT), today=T)
    assert "Bank statement read" in r[0]

    r = chat.handle("c1", "skip", today=T)
    assert "come back" in r[0]

    r = chat.handle("c1", "list", today=T)
    assert "Your documents" in r[0] and "Looks good" in r[0]

    s = chat.store.get("c1")
    for item in list(s.collection["items"]):
        if item["status"] == "pending":
            chat.handle_file("c1", f"{item['id']}.pdf", b"%PDF-1.4 dummy", doc_id=item["id"], today=T)
    s = chat.store.get("c1")
    assert s.collection["case"]["state"] == "in_review"
    assert all(i["status"] != "pending" for i in s.collection["items"])


def test_bad_photo_is_asked_again(chat):
    _plan(chat, "c2")
    chat.handle("c2", "START", today=T)
    chat.handle("c2", "AGREE", today=T)
    chat.handle("c2", "skip", today=T)                            # skip passport
    r = chat.handle_file("c2", "tiny.png", png(200, 200), today=T)
    assert "Please send it again" in r[0]
    assert chat.store.get("c2").collection["current"] == "photo"


def test_wrong_file_type(chat):
    _plan(chat, "c3")
    chat.handle("c3", "START", today=T)
    chat.handle("c3", "AGREE", today=T)
    assert "JPG, PNG or PDF" in chat.handle_file("c3", "x.exe", b"MZ", today=T)[0]


def test_visa_free_trip_has_nothing_to_collect(chat):
    for m in ["hi", "Nepal 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "no"]:
        chat.handle("c4", m, today=T)
    assert "no documents to prepare" in chat.handle("c4", "START", today=T)[0]


def test_upload_endpoint(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from visa_agent import api
    monkeypatch.setenv("VISA_AGENT_DATA_DIR", str(tmp_path))
    api._chat = None
    client = TestClient(api.app)
    for m in ["NEW", "France 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "0", "no", "START", "AGREE"]:
        out = client.post("/chat", json={"user_id": "web-upload000000010000", "text": m}).json()
    assert out["collection"]["current"] == "passport"
    out = client.post("/upload", data={"user_id": "web-upload000000010000", "doc_id": "photo"},
                      files={"file": ("me.png", png(600, 771), "image/png")}).json()
    photo_item = next(i for i in out["collection"]["items"] if i["id"] == "photo")
    assert photo_item["status"] == "ok"
    api._chat = None


def test_indian_passport_ok():
    r = check_passport(text=f"{IN1}\n{IN2}", needed_until=date(2027, 8, 15), expected_expiry="2029-03-09", today=T)
    assert r.status == DocStatus.OK, r.messages
    assert r.fields["passport_number"] == "Z1234567"


def test_passport_ocr_from_image_if_tesseract():
    import shutil
    from PIL import ImageFont
    if not shutil.which("tesseract"):
        pytest.skip("tesseract not installed")
    pytest.importorskip("pytesseract")
    font = None
    for path in ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/System/Library/Fonts/Menlo.ttc"]:
        try:
            font = ImageFont.truetype(path, 28); break
        except OSError:
            pass
    if font is None:
        pytest.skip("no monospace font")
    img = Image.new("RGB", (900, 140), "white")
    d = ImageDraw.Draw(img)
    d.text((20, 20), IN1, fill="black", font=font)
    d.text((20, 75), IN2, fill="black", font=font)
    buf = io.BytesIO(); img.save(buf, "PNG")
    r = check_passport(image=buf.getvalue(), today=T)
    assert r.fields.get("passport_number") == "Z1234567", r.messages
