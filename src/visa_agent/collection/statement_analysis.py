"""Reads the transactions in a bank statement and looks for what consulates look for.

Visa officers do not just read the closing balance. They look at how the money
got there. The classic refusal pattern is "parked funds": a large deposit shortly
before applying, with no history to explain it. They also look for a steady
income (salary credits that match the payslips) and for bounced payments.

Indian bank statements have no common layout, so this works from one fact every
statement shares: each transaction line has a date and ends with the running
balance. The change in balance tells us whether a line is a credit or a debit,
so we never have to guess which column is which. Lines that don't fit are
skipped and counted, and everything found is shown to the expert, never used to
reject a file on its own.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from statistics import median
from typing import Optional

_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE = re.compile(
    r"^\s*(?P<d>\d{1,2})[/\-. ](?P<m>\d{1,2}|[A-Za-z]{3})[/\-. ](?P<y>\d{2,4})\b")
_NUM = re.compile(r"(?<![\w/])(-?\d{1,3}(?:,\d{2,3})*(?:\.\d{1,2})|-?\d+\.\d{2})(?:\s*(Cr|CR|Dr|DR))?(?![\w/])")
_SALARY = re.compile(r"\b(sal(ary)?|payroll|sal\s*cr|monthly\s*pay)\b", re.I)
_BOUNCE = re.compile(r"\b(return(ed)?|bounce|insufficient|insuff|chq\s*ret|ecs\s*ret|nach\s*ret|reversal\s*charge)\b", re.I)
_SELF = re.compile(r"\b(self|own\s*a/?c|fd\s*(closure|break|premat)|sweep|rd\s*matur)\b", re.I)


@dataclass
class Txn:
    day: date
    desc: str
    amount: float          # + credit, - debit
    balance: float


@dataclass
class Analysis:
    transactions: list[Txn] = field(default_factory=list)
    skipped_lines: int = 0

    # ---------- results ----------
    def summary(self, *, closing: Optional[float] = None, employment: Optional[str] = None,
                parked_window_days: int = 30) -> dict:
        tx = self.transactions
        if len(tx) < 3:
            return {"read": False, "transactions": len(tx),
                    "note": "Could not read the transaction lines; the expert will read the statement."}
        start, end = tx[0].day, tx[-1].day
        days = max(1, (end - start).days)
        avg = self.average_daily_balance()
        closing = tx[-1].balance if closing is None else closing
        credits = [t for t in tx if t.amount > 0]
        salary = self.salary_credits()
        big_recent = self.large_recent_credits(window_days=parked_window_days)
        bounces = [t for t in tx if _BOUNCE.search(t.desc)]
        out = {
            "read": True,
            "transactions": len(tx),
            "period_days": days,
            "average_daily_balance_inr": round(avg),
            "minimum_balance_inr": round(min(t.balance for t in tx)),
            "closing_balance_inr": round(closing),
            "total_credits_inr": round(sum(t.amount for t in credits)),
            "salary_credits": [{"date": t.day.isoformat(), "amount_inr": round(t.amount)} for t in salary],
            "large_recent_credits": [{"date": t.day.isoformat(), "amount_inr": round(t.amount), "description": t.desc[:60]}
                                     for t in big_recent],
            "bounced_or_returned": [{"date": t.day.isoformat(), "description": t.desc[:60]} for t in bounces],
            "lines_not_read": self.skipped_lines,
        }
        out["findings"] = self._findings(out, employment)
        return out

    def average_daily_balance(self) -> float:
        """Balance held each day, averaged (what a banker means by average balance)."""
        tx = self.transactions
        total, days = 0.0, 0
        for a, b in zip(tx, tx[1:]):
            gap = (b.day - a.day).days
            total += a.balance * gap
            days += gap
        return total / days if days else tx[-1].balance

    def salary_credits(self) -> list[Txn]:
        named = [t for t in self.transactions if t.amount > 0 and _SALARY.search(t.desc)]
        if named:
            return named
        # No "SALARY" word: look for a credit of about the same size in most months.
        credits = [t for t in self.transactions if t.amount >= 10000]
        best: list[Txn] = []
        for c in credits:
            similar = [t for t in credits if abs(t.amount - c.amount) <= 0.1 * c.amount]
            months = {(t.day.year, t.day.month) for t in similar}
            if len(months) >= 3 and len(similar) <= len(months) + 1 and len(similar) > len(best):
                best = similar
        return best

    def large_recent_credits(self, window_days: int = 30) -> list[Txn]:
        """Credits in the last `window_days` that are big compared with how the account usually looks.
        Salary and the customer's own FD/sweep transfers are explained money, so they don't count."""
        tx = self.transactions
        end = tx[-1].day
        typical = median([t.balance for t in tx])
        salary = {id(t) for t in self.salary_credits()}
        out = []
        for t in tx:
            if t.amount <= 0 or id(t) in salary or _SELF.search(t.desc):
                continue
            if (end - t.day).days <= window_days and t.amount >= max(100000, 0.5 * typical):
                out.append(t)
        return out

    def _findings(self, s: dict, employment: Optional[str]) -> list[dict]:
        f = []
        if s["large_recent_credits"]:
            total = sum(x["amount_inr"] for x in s["large_recent_credits"])
            f.append({"code": "parked_funds", "severity": "warn",
                      "message": f"Rs {total:,} came in during the last month of the statement "
                                 f"({len(s['large_recent_credits'])} large deposit{'s' if len(s['large_recent_credits']) > 1 else ''}). "
                                 "Consulates often ask where recent large deposits came from. Keep proof ready "
                                 "(FD closure, property or gift deed, loan letter) or add an older statement."})
        avg, closing = s["average_daily_balance_inr"], s["closing_balance_inr"]
        if avg > 0 and closing > 2.5 * avg and closing - avg > 100000:
            f.append({"code": "balance_jump", "severity": "warn",
                      "message": f"Your closing balance (Rs {closing:,}) is much higher than your average balance "
                                 f"(Rs {avg:,}). Officers usually look at the average, not the last day."})
        if s["bounced_or_returned"]:
            f.append({"code": "bounced", "severity": "warn",
                      "message": f"{len(s['bounced_or_returned'])} returned or bounced payment(s) appear. Our expert will "
                                 "check whether a short note is needed."})
        if employment == "salaried" and not s["salary_credits"] and s["period_days"] >= 60:
            f.append({"code": "no_salary_seen", "severity": "info",
                      "message": "We couldn't see monthly salary credits in this account. If your salary goes to another "
                                 "bank, add that statement too."})
        if s["salary_credits"]:
            amounts = [x["amount_inr"] for x in s["salary_credits"]]
            f.append({"code": "salary_seen", "severity": "info",
                      "message": f"{len(amounts)} salary credit(s) seen, typically Rs {round(median(amounts)):,}. "
                                 "They should match your salary slips."})
        return f


def _to_date(m: re.Match) -> Optional[date]:
    d, mo, y = m.group("d"), m.group("m"), m.group("y")
    month = int(mo) if mo.isdigit() else _MONTHS.get(mo.lower())
    if not month:
        return None
    year = int(y) + (2000 if len(y) == 2 else 0)
    try:
        return date(year, month, int(d))
    except ValueError:
        return None


def _money(s: str) -> float:
    return float(s.replace(",", ""))


def analyse(text: str) -> Analysis:
    """Turn statement text into transactions, using running balances to tell credits from debits."""
    an = Analysis()
    prev_balance: Optional[float] = None
    for raw in text.splitlines():
        m = _DATE.match(raw)
        if not m:
            continue
        day = _to_date(m)
        nums = [(n.group(1), n.group(2)) for n in _NUM.finditer(raw[m.end():])]
        if day is None or len(nums) < 2:
            if day is not None and len(nums) == 1 and re.search(r"opening|b/f|brought", raw, re.I):
                prev_balance = _money(nums[0][0])          # opening balance line
            else:
                an.skipped_lines += 1
            continue
        bal_txt, bal_side = nums[-1]
        balance = _money(bal_txt) * (-1 if (bal_side or "").lower() == "dr" else 1)
        amt = _money(nums[-2][0])
        desc = re.sub(r"\s+", " ", _NUM.sub("", raw[m.end():])).strip()
        if prev_balance is not None:
            delta = round(balance - prev_balance, 2)
            if abs(abs(delta) - amt) > 0.02 * max(amt, 1) + 1:
                # The two numbers don't add up (multi-line description, a column we misread): skip the line,
                # but keep its balance as the new anchor so the next line still works.
                an.skipped_lines += 1
                prev_balance = balance
                continue
            signed = delta
        else:
            # First line: no previous balance, so use the Cr/Dr marker or the word in the description.
            signed = -amt if re.search(r"\b(dr|debit|withdraw|atm|pos|upi/dr|to\s)\b", raw, re.I) else amt
        an.transactions.append(Txn(day, desc, signed, balance))
        prev_balance = balance
    an.transactions.sort(key=lambda t: t.day)
    return an
