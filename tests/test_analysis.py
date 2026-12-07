"""Bank statement analysis and cross-document checks, on synthetic statements."""
from datetime import date

from visa_agent import samples
from visa_agent.collection.bank import check_bank_statement, pdf_text
from visa_agent.collection.checks import DocStatus
from visa_agent.collection.statement_analysis import analyse

T = date(2026, 12, 7)
END = date(2026, 12, 3)


def _read(**kw):
    text = pdf_text(samples.statement_pdf(end=END, **kw))
    return analyse(text)


def test_reads_every_transaction_and_tells_credit_from_debit():
    an = _read()
    s = an.summary(employment="salaried")
    lines = [x for x in samples.statement_lines(end=END) if x[:2].isdigit() and "Opening" not in x]
    assert s["read"] and s["transactions"] == len(lines) and s["lines_not_read"] == 0
    assert all(t.amount > 0 for t in an.transactions if "SALARY" in t.desc)
    assert all(t.amount < 0 for t in an.transactions if "UPI/DR" in t.desc)
    assert len(s["salary_credits"]) == 3 and s["salary_credits"][0]["amount_inr"] == 85000
    assert s["large_recent_credits"] == [] and not [f for f in s["findings"] if f["severity"] == "warn"]


def test_average_balance_is_time_weighted():
    an = analyse("01/01/2027 Opening Balance 100.00\n"
                 "01/01/2027 NEFT/CR 900.00 1,000.00\n"
                 "21/01/2027 UPI/DR 990.00 10.00\n"
                 "31/01/2027 UPI/DR 5.00 5.00\n")
    # 1,000 held for 20 days, 10 for 10 days -> 670
    assert round(an.average_daily_balance()) == 670


def test_parked_funds_are_flagged():
    s = _read(parked=400000).summary()
    assert len(s["large_recent_credits"]) == 1 and s["large_recent_credits"][0]["amount_inr"] == 400000
    codes = {f["code"] for f in s["findings"]}
    assert "parked_funds" in codes


def test_salary_is_not_parked_money():
    s = _read(salary=300000, opening=50000).summary()
    assert s["large_recent_credits"] == []


def test_bounced_payment_is_flagged():
    s = _read(bounce=True).summary()
    assert s["bounced_or_returned"] and "bounced" in {f["code"] for f in s["findings"]}


def test_indian_digit_grouping_and_dr_balances():
    an = analyse("01/04/2026 Opening Balance 4,20,000.00\n"
                 "02/04/2026 RTGS/CR/PROPERTY SALE 12,50,000.00 16,70,000.00\n"
                 "03/04/2026 CHQ/DR 17,00,000.00 30,000.00 Dr\n")
    assert [t.amount for t in an.transactions] == [1250000.0, -1700000.0]
    assert an.transactions[-1].balance == -30000.0


def test_garbage_text_is_not_read():
    s = analyse("hello\nworld\n12/12/2026 nothing\n").summary()
    assert s["read"] is False


def test_bank_check_warns_on_parked_funds_and_keeps_analysis():
    data = samples.statement_pdf(end=END, parked=500000)
    r = check_bank_statement(data, today=T, passport_name="Rahul Kumar Sharma", trip_nights=8, per_day_inr=6000,
                             employment="salaried")
    assert r.status == DocStatus.WARN
    assert any("where recent large deposits came from" in m for m in r.messages)
    assert r.fields["analysis"]["read"] and r.fields["holder"] == "RAHUL KUMAR SHARMA"


def test_clean_statement_passes():
    r = check_bank_statement(samples.statement_pdf(end=END), today=T, passport_name="Rahul Kumar Sharma",
                             trip_nights=8, per_day_inr=6000, employment="salaried")
    assert r.status == DocStatus.OK, r.messages
    assert any("salary credit" in m for m in r.messages)


# ---------- cross-document ----------

class _S:
    def __init__(self, items, data):
        self.collection = {"items": items}
        self.data = data


def _pp(**kw):
    f = {"surname": "SHARMA", "given_names": "RAHUL KUMAR", "birth_date": "1992-03-15",
         "expiry_date": "2031-01-01", "nationality": "IND"}
    f.update(kw)
    return {"id": "passport", "fields": f}


def test_consistency_all_good():
    from visa_agent.collection import consistency
    s = _S([_pp(), {"id": "bank_statement", "fields": {"holder": "Rahul Kumar Sharma"}}],
           {"age": 34, "passport_expires": "2031-01-01"})
    f = consistency.check(s, T)
    assert [x["code"] for x in f] == ["name_bank_ok"]


def test_consistency_catches_mismatches():
    from visa_agent.collection import consistency
    s = _S([_pp(nationality="NPL"), {"id": "bank_statement", "fields": {"holder": "Sunita Verma"}}],
           {"age": 25, "passport_expires": "2030-06-01"})
    codes = {x["code"] for x in consistency.check(s, T)}
    assert codes == {"name_bank_mismatch", "age_mismatch", "expiry_mismatch", "not_indian_passport"}


def test_consistency_runs_inside_the_collection_flow(brain, tmp_path):
    from visa_agent.collection.store import DocumentStore
    from visa_agent.conversation.flow import DiscoveryChat, SessionStore
    docs = DocumentStore(tmp_path)
    chat = DiscoveryChat(brain, store=SessionStore(tmp_path / "s", fernet=docs.fernet), doc_store=docs)
    for m in ["NEW", "France 5", "10 Feb 2027 to 15 Feb 2027", "1", "1", "34", "10 Mar 2019 and 9 Mar 2029", "0", "no", "START", "AGREE"]:
        chat.handle("c1", m, today=T)
    l1, l2 = samples.mrz_lines("SHARMA", "RAHUL KUMAR", "Z1234567", date(1992, 3, 15), date(2029, 3, 9))
    chat.handle("c1", f"{l1}\n{l2}", today=T)
    chat.handle_file("c1", "s.pdf", samples.statement_pdf(end=END, holder="SUNITA VERMA"), doc_id="bank_statement", today=T)
    s = chat.store.get("c1")
    assert "name_bank_mismatch" in {f["code"] for f in s.collection["consistency"]}
