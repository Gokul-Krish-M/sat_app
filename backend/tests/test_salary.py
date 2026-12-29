"""Salary calculator: day rules, overnight shifts, month totals, edits, finalization."""

import threading
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import AttendanceEvent, EventType, SalaryAdjustment, User
from app.services import salary as sal
from app.services.attendance import local_today, next_event_type
from scripts.seed_salary import EMPLOYEES, seed
from tests.conftest import PASSWORD, login, make_employee


def at(day: date, hh: int, mm: int = 0) -> datetime:
    local = datetime.combine(day, time(hh, mm), tzinfo=get_settings().tz)
    return local.astimezone(UTC).replace(tzinfo=None)


def add(user_id: int, *events: tuple[str, date, int, int]):
    with SessionLocal() as db:
        for typ, day, hh, mm in events:
            db.add(AttendanceEvent(user_id=user_id, clocked_by_id=user_id, device_pk=1,
                                   device_owner_name="own", type=typ, status="accepted",
                                   ts=at(day, hh, mm)))
        db.commit()


def uid(name: str) -> int:
    with SessionLocal() as db:
        return db.query(User).filter_by(name=name).one().id


@pytest.fixture
def payroll(client, admin):
    with SessionLocal() as db:
        seed(db)
    return admin


def jan_month(user_id: int):
    """January 2026: 1 Jan is a Thursday; 4 Jan a Sunday; 26 Jan Republic Day (Monday)."""
    d = date
    add(user_id,
        ("IN", d(2026, 1, 5), 9, 0), ("OUT", d(2026, 1, 5), 18, 30),  # 9.5 h: 1 shift, 1.5 OT
        ("IN", d(2026, 1, 6), 9, 0), ("OUT", d(2026, 1, 6), 15, 0),  # 6 h: 0 shift, 6 OT
        ("IN", d(2026, 1, 4), 9, 0), ("OUT", d(2026, 1, 4), 17, 0),  # Sunday 8 h: 1 shift
        ("IN", d(2026, 1, 7), 22, 0), ("OUT", d(2026, 1, 8), 7, 0),  # night 9 h: 1 shift, 1 OT
        ("IN", d(2026, 1, 26), 9, 0), ("OUT", d(2026, 1, 26), 17, 0),  # holiday 8 h: 1 shift
        ("IN", d(2026, 1, 31), 22, 0), ("OUT", d(2026, 2, 1), 6, 0))  # across month: Jan


def line(slip, key):
    return next(x for x in slip["lines"] if x["key"] == key)


# ---------------------------------------------------------------- rules


@pytest.mark.parametrize("hours,expect", [
    ("9.5", (1, "1.5")), ("8", (1, "0")), ("8.01", (1, "0.01")), ("7.99", (0, "7.99")),
    ("6", (0, "6")), ("0", (0, "0")), ("16", (1, "8"))])
def test_day_rule(hours, expect):
    shifts, ot = sal.day_figures(Decimal(hours))
    assert (shifts, ot) == (expect[0], Decimal(expect[1]))


@pytest.mark.parametrize("amount,words", [
    ("0", "Rupees Zero Only"),
    ("1", "Rupees One Only"),
    ("15", "Rupees Fifteen Only"),
    ("100", "Rupees One Hundred Only"),
    ("2000", "Rupees Two Thousand Only"),
    ("7431.88", "Rupees Seven Thousand Four Hundred Thirty One and Eighty Eight Paise Only"),
    ("21590.5", "Rupees Twenty One Thousand Five Hundred Ninety and Fifty Paise Only"),
    ("100000", "Rupees One Lakh Only"),
    ("234567.05", "Rupees Two Lakh Thirty Four Thousand Five Hundred Sixty Seven and Five Paise Only"),
    ("12345678", "Rupees One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight Only"),
])
def test_amount_in_words(amount, words):
    assert sal.amount_in_words(Decimal(amount)) == words


def test_money_rounds_half_up():
    assert sal.money(Decimal("3") * Decimal("45.875")) == Decimal("137.63")  # 137.625
    assert sal.money(Decimal("8.5") * Decimal("103.75")) == Decimal("881.88")  # 881.875


# ---------------------------------------------------------------- seed


def test_seed_loads_14_employees_with_exact_rates_and_is_idempotent(client, payroll):
    emps = client.get("/admin/salary/employees", headers=payroll).json()
    assert len(emps) == 14
    by = {e["name"]: e["config"] for e in emps}
    for name, wage, transport, ot in EMPLOYEES:
        c = by[name]
        assert (Decimal(c["daily_wage"]), Decimal(c["transport"]), Decimal(c["ot_rate"])) == \
            (Decimal(wage), Decimal(transport), Decimal(ot)), name
    for name in ("Bahadur", "Ramasamy", "Mukesh Murmu", "Anil Baskey", "Munnalal", "Ramlal",
                 "Chandra Praba"):
        assert by[name]["sunday_eligible"] is False and by[name]["holiday_eligible"] is False
    assert by["A. Sundar Raj"]["sunday_eligible"] is True
    # Admin edit survives a re-run of the seed
    client.put(f"/admin/salary/employees/{uid('Kalidas')}/config", headers=payroll,
               json={"daily_wage": "520", "transport": "0", "ot_rate": "65"})
    with SessionLocal() as db:
        assert seed(db) == {"employees_created": 0, "rates_set": 0, "holidays_added": 0}
    emps = client.get("/admin/salary/employees", headers=payroll).json()
    assert len(emps) == 14
    assert next(e for e in emps if e["name"] == "Kalidas")["config"]["daily_wage"] == "520.000"


# ---------------------------------------------------------------- month calculation


def test_full_month_salary_with_overnight_sunday_and_holiday(client, payroll):
    sundar = uid("A. Sundar Raj")
    jan_month(sundar)
    s = client.get(f"/admin/salary/{sundar}/2026/1", headers=payroll).json()
    assert s["status"] == "new" and s["name"] == "A. Sundar Raj"
    assert s["summary"]["shifts"] == 5 and Decimal(s["summary"]["overtime_hours"]) == Decimal("8.5")
    assert s["summary"]["sundays_worked"] == 1 and s["summary"]["holidays_worked"] == 1
    assert (line(s, "days")["quantity"], Decimal(line(s, "days")["amount"])) == ("5", Decimal("4150"))
    assert Decimal(line(s, "transport")["amount"]) == Decimal("2000")
    assert Decimal(line(s, "holidays")["amount"]) == Decimal("200")
    assert Decimal(line(s, "sundays")["amount"]) == Decimal("200")
    assert Decimal(line(s, "overtime")["amount"]) == Decimal("881.88")
    assert s["total"] == "7431.88"
    assert s["amount_in_words"].startswith("Rupees Seven Thousand Four Hundred Thirty One")
    days = {d["day"]: d for d in s["days"]}
    night = days["2026-01-07"]  # overnight shift counted on its clock-in day
    assert (Decimal(night["worked_hours"]), night["shifts"], Decimal(night["overtime_hours"])) \
        == (Decimal("9"), 1, Decimal("1"))
    assert "2026-01-08" not in days
    assert days["2026-01-04"]["is_sunday"] and days["2026-01-26"]["is_holiday"]
    assert days["2026-01-26"]["holiday_name"] == "Republic Day"
    assert days["2026-01-31"]["shifts"] == 1  # night shift into 1 Feb stays in January
    feb = client.get(f"/admin/salary/{sundar}/2026/2", headers=payroll).json()
    assert feb["summary"]["shifts"] == 0 and feb["days"] == []


def test_excluded_employees_get_no_sunday_or_holiday_pay(client, payroll):
    bahadur = uid("Bahadur")
    jan_month(bahadur)
    s = client.get(f"/admin/salary/{bahadur}/2026/1", headers=payroll).json()
    assert Decimal(line(s, "sundays")["amount"]) == 0 and Decimal(line(s, "holidays")["amount"]) == 0
    # 5 x 434 + 0 + 0 + 0 + 8.5 x 54.25 = 2170 + 461.125 -> 2631.13
    assert s["total"] == "2631.13"
    r = client.post(f"/admin/salary/{bahadur}/2026/1/calculate", headers=payroll,
                    json={"overrides": {"sundays": {"quantity": "2", "rate": "200"}}})
    assert r.status_code == 422 and "not eligible" in r.json()["detail"]


def test_missing_clock_out_is_flagged_not_counted(client, payroll):
    k = uid("Kalidas")
    add(k, ("IN", date(2026, 3, 2), 9, 0))  # never clocked out
    s = client.get(f"/admin/salary/{k}/2026/3", headers=payroll).json()
    assert s["summary"]["missing_out_days"] == 1 and s["summary"]["shifts"] == 0
    assert any("without a clock-out" in w for w in s["warnings"])


# ---------------------------------------------------------------- edits & validation


def test_editing_quantities_and_rates_recalculates(client, payroll):
    sundar = uid("A. Sundar Raj")
    jan_month(sundar)
    r = client.post(f"/admin/salary/{sundar}/2026/1/calculate", headers=payroll, json={"overrides": {
        "days": {"quantity": "26"},
        "overtime": {"rate": "100"},
        "transport": {"amount": "1500"},
        "sundays": {"quantity": "3"},
    }}).json()
    assert line(r, "days")["amount"] == "21580.00" and line(r, "days")["edited"] == ["quantity"]
    assert line(r, "overtime")["amount"] == "850.00"  # 8.5 x 100
    assert line(r, "transport")["amount"] == "1500.00"
    assert line(r, "sundays")["amount"] == "600.00"
    assert r["total"] == "24730.00"  # 21580 + 1500 + 200 + 600 + 850
    assert r["amount_in_words"] == "Rupees Twenty Four Thousand Seven Hundred Thirty Only"
    # Calculate does not save
    assert client.get(f"/admin/salary/{sundar}/2026/1", headers=payroll).json()["status"] == "new"


@pytest.mark.parametrize("overrides", [
    {"days": {"quantity": "-1"}},
    {"days": {"quantity": "32"}},
    {"days": {"quantity": "abc"}},
    {"days": {"quantity": "NaN"}},
    {"days": {"quantity": "Infinity"}},
    {"days": {"quantity": True}},
    {"days": {"quantity": "1.234"}},  # max 2 decimals
    {"overtime": {"rate": "10.1234"}},  # max 3 decimals
    {"overtime": {"quantity": "745"}},
    {"transport": {"quantity": "1"}},  # transport has an amount only
    {"days": {"amount": "999"}},  # amount is computed, not entered
    {"bonus": {"amount": "1"}},
    {"days": "26"},
])
def test_invalid_edits_rejected(client, payroll, overrides):
    k = uid("Kalidas")
    r = client.post(f"/admin/salary/{k}/2026/1/calculate", headers=payroll,
                    json={"overrides": overrides})
    assert r.status_code == 422, overrides


def test_month_validation(client, payroll):
    k = uid("Kalidas")
    assert client.get(f"/admin/salary/{k}/2026/13", headers=payroll).status_code == 422
    assert client.get(f"/admin/salary/{k}/2019/5", headers=payroll).status_code == 422
    nxt = date.today().replace(day=28) + timedelta(days=10)
    assert client.get(f"/admin/salary/{k}/{nxt.year}/{nxt.month}",
                      headers=payroll).status_code == 422
    assert client.get("/admin/salary/99999/2026/1", headers=payroll).status_code == 404


# ---------------------------------------------------------------- drafts, finalize, history


def test_draft_keeps_edits_and_logs_adjustments_without_touching_attendance(client, payroll):
    sundar = uid("A. Sundar Raj")
    jan_month(sundar)
    with SessionLocal() as db:
        before = [(e.id, e.ts, e.type) for e in db.query(AttendanceEvent).order_by(AttendanceEvent.id)]
    r = client.put(f"/admin/salary/{sundar}/2026/1", headers=payroll,
                   json={"overrides": {"days": {"quantity": "6"}}})
    assert r.status_code == 200 and r.json()["status"] == "draft"
    s = client.get(f"/admin/salary/{sundar}/2026/1", headers=payroll).json()
    assert s["status"] == "draft" and line(s, "days")["quantity"] == "6.00"
    adj = client.get(f"/admin/salary/{sundar}/2026/1/adjustments", headers=payroll).json()
    assert [(a["line"], a["field"], a["old"], a["new"]) for a in adj if a["field"] == "quantity"] \
        == [("days", "quantity", "5", "6.00")]
    with SessionLocal() as db:
        after = [(e.id, e.ts, e.type) for e in db.query(AttendanceEvent).order_by(AttendanceEvent.id)]
    assert before == after  # original clock records untouched


def test_finalized_slip_is_frozen_even_when_rates_change(client, payroll):
    sundar = uid("A. Sundar Raj")
    jan_month(sundar)
    fin = client.post(f"/admin/salary/{sundar}/2026/1/finalize", headers=payroll,
                      json={"overrides": {}}).json()
    assert fin["status"] == "finalized" and fin["total"] == "7431.88"
    assert fin["slip_date"] == str(date.today()) or fin["slip_date"]
    client.put(f"/admin/salary/employees/{sundar}/config", headers=payroll,
               json={"daily_wage": "1000", "transport": "0", "ot_rate": "200"})
    add(sundar, ("IN", date(2026, 1, 20), 9, 0), ("OUT", date(2026, 1, 20), 17, 0))
    again = client.get(f"/admin/salary/{sundar}/2026/1", headers=payroll).json()
    assert again["total"] == "7431.88" and again["config"]["daily_wage"] == "830.000"
    assert again["summary"]["shifts"] == 5
    for method, path in (("put", ""), ("post", "/calculate"), ("post", "/finalize")):
        r = getattr(client, method)(f"/admin/salary/{sundar}/2026/1{path}", headers=payroll,
                                    json={"overrides": {}})
        assert r.status_code == 409, path
    # Rate history: initial + the edit
    hist = client.get(f"/admin/salary/employees/{sundar}/config/history", headers=payroll).json()
    assert [h["values"]["daily_wage"] for h in hist] == ["1000.000", "830.000"]
    # A new month uses the new rates
    feb = client.get(f"/admin/salary/{sundar}/2026/2", headers=payroll).json()
    assert feb["config"]["daily_wage"] == "1000.000"


def _pdf_text(data: bytes) -> str:
    """Text drawn in a PDF made by fpdf2 (its page streams are zlib-compressed)."""
    import re
    import zlib
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        try:
            out.append(zlib.decompress(m.group(1)).decode("latin-1"))
        except zlib.error:
            out.append(m.group(1).decode("latin-1"))
    return "\n".join(out)


def test_finalized_slip_downloads_as_pdf(client, payroll, monkeypatch):
    sundar = uid("A. Sundar Raj")
    jan_month(sundar)
    url = f"/admin/salary/{sundar}/2026/1/pdf"
    # Not finalized yet: no download
    assert client.get(url, headers=payroll).status_code == 409
    client.put(f"/admin/salary/{sundar}/2026/1", headers=payroll, json={"overrides": {}})
    assert client.get(url, headers=payroll).status_code == 409  # a draft isn't enough
    client.post(f"/admin/salary/{sundar}/2026/1/finalize", headers=payroll,
                json={"overrides": {}})
    monkeypatch.setattr(get_settings(), "company_name", "SAT Textiles")

    r = client.get(url, headers=payroll)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    emp_code = client.get(f"/admin/salary/{sundar}/2026/1", headers=payroll).json()["emp_code"]
    assert f'filename="salary_slip_{emp_code}_January_2026.pdf"' in r.headers["content-disposition"]
    assert r.content.startswith(b"%PDF")
    text = _pdf_text(r.content)
    for expected in ("SAT Textiles", "SALARY SLIP", "January 2026", "A. Sundar Raj", emp_code,
                     "Finalized", "Rs. 7,431.88", "Seven Thousand Four Hundred Thirty One",
                     "Rates used on this slip".upper(), "Daily wage", "Rs. 830.00",
                     "EARNINGS", "Basic", "Total", "ATTENDANCE", "Days worked",
                     "Daily breakdown".upper(), "05 Jan", "Sunday", "next day",
                     "Authorised signatory"):
        assert expected in text, expected
    # Rates changed after finalizing: the PDF still shows the frozen ones
    client.put(f"/admin/salary/employees/{sundar}/config", headers=payroll,
               json={"daily_wage": "1000", "transport": "0", "ot_rate": "200"})
    text = _pdf_text(client.get(url, headers=payroll).content)
    assert "Rs. 830.00" in text and "Rs. 7,431.88" in text

    # Employees can't download slips
    make_employee(client, payroll, "9000000555", "Viewer", enroll_face=False)
    emp, _ = login(client, "9000000555", PASSWORD, "viewer-phone")
    assert client.get(url, headers=emp).status_code == 403


def test_rupee_format():
    from app.services.payslip_pdf import rupees
    assert rupees("7431.88") == "Rs. 7,431.88"
    assert rupees("1234567") == "Rs. 12,34,567.00"
    assert rupees("0") == "Rs. 0.00"
    assert rupees("999.5") == "Rs. 999.50"


def test_concurrent_finalize_only_once(client, payroll):
    k = uid("Kalidas")
    codes = []

    def go():
        codes.append(TestClient(app).post(f"/admin/salary/{k}/2026/1/finalize", headers=payroll,
                                          json={"overrides": {}}).status_code)

    ts = [threading.Thread(target=go) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200, 409, 409]


def test_editing_one_employee_rates_does_not_affect_others(client, payroll):
    before = {e["name"]: e["config"] for e in client.get("/admin/salary/employees",
                                                          headers=payroll).json()}
    r = client.put(f"/admin/salary/employees/{uid('Ramesh')}/config", headers=payroll,
                   json={"daily_wage": "525.5", "transport": "100", "ot_rate": "65.688",
                         "sunday_eligible": False})
    assert r.status_code == 200 and r.json()["daily_wage"] == "525.500"
    after = {e["name"]: e["config"] for e in client.get("/admin/salary/employees",
                                                         headers=payroll).json()}
    assert after["Ramesh"]["sunday_eligible"] is False
    assert {k: v for k, v in after.items() if k != "Ramesh"} == \
        {k: v for k, v in before.items() if k != "Ramesh"}
    bad = client.put(f"/admin/salary/employees/{uid('Ramesh')}/config", headers=payroll,
                     json={"daily_wage": "-5", "transport": "0", "ot_rate": "1"})
    assert bad.status_code == 422


def test_holidays_admin(client, payroll):
    k = uid("K. Nagaraj")
    add(k, ("IN", date(2026, 4, 14), 9, 0), ("OUT", date(2026, 4, 14), 17, 0))
    s = client.get(f"/admin/salary/{k}/2026/4", headers=payroll).json()
    assert s["summary"]["holidays_worked"] == 0
    r = client.post("/admin/salary/holidays", headers=payroll,
                    json={"day": "2026-04-14", "name": "Tamil New Year"})
    assert r.status_code == 201
    assert client.post("/admin/salary/holidays", headers=payroll,
                       json={"day": "2026-04-14", "name": "dup"}).status_code == 409
    s = client.get(f"/admin/salary/{k}/2026/4", headers=payroll).json()
    assert s["summary"]["holidays_worked"] == 1 and Decimal(line(s, "holidays")["amount"]) == 200
    names = [h["name"] for h in client.get("/admin/salary/holidays?year=2026", headers=payroll).json()]
    assert names == ["Republic Day", "Tamil New Year", "Independence Day", "Gandhi Jayanti"]
    assert client.delete(f"/admin/salary/holidays/{r.json()['id']}", headers=payroll).status_code == 204


# ---------------------------------------------------------------- access


def test_salary_is_admin_only(client, payroll):
    make_employee(client, payroll, "9000000001", "Asha", enroll_face=False)
    emp, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    k = uid("Kalidas")
    for method, path in [("get", "/admin/salary/employees"),
                         ("get", f"/admin/salary/{k}/2026/1"),
                         ("post", f"/admin/salary/{k}/2026/1/calculate"),
                         ("put", f"/admin/salary/{k}/2026/1"),
                         ("post", f"/admin/salary/{k}/2026/1/finalize"),
                         ("put", f"/admin/salary/employees/{k}/config"),
                         ("get", "/admin/salary/holidays")]:
        kw = {"json": {"overrides": {}}} if method != "get" else {}
        assert getattr(client, method)(path, headers=emp, **kw).status_code == 403, path
        assert getattr(client, method)(path, **kw).status_code == 401, path


# ---------------------------------------------------------------- clock-in across midnight


def test_clock_out_after_midnight_is_an_out(client, payroll):
    k = uid("Kalidas")
    now = datetime.now(UTC).replace(tzinfo=None)
    with SessionLocal() as db:
        db.add(AttendanceEvent(user_id=k, clocked_by_id=k, type="IN", status="accepted",
                               ts=now - timedelta(hours=9)))
        db.commit()
        assert next_event_type(db, k) == EventType.OUT  # open shift, even across midnight
        db.query(AttendanceEvent).update({AttendanceEvent.ts: now - timedelta(hours=30)})
        db.commit()
        assert next_event_type(db, k) == EventType.IN  # forgotten clock-out: new shift


# ---------------------------------------------------------------- shift hours


def test_day_rule_with_a_longer_shift():
    ten = Decimal("10")
    assert sal.day_figures(Decimal("9.5"), ten) == (0, Decimal("9.5"))
    assert sal.day_figures(Decimal("10"), ten) == (1, Decimal("0"))
    assert sal.day_figures(Decimal("12"), ten) == (1, Decimal("2"))


def test_shift_hours_per_employee_drive_shifts_overtime_and_history(client, payroll):
    sundar, ramesh = uid("A. Sundar Raj"), uid("Ramesh")
    cfg = client.get("/admin/salary/employees", headers=payroll).json()
    assert {e["config"]["shift_hours"] for e in cfg} == {"8.00"}  # default for everyone

    rates = next(e["config"] for e in cfg if e["user_id"] == sundar)
    r = client.put(f"/admin/salary/employees/{sundar}/config", headers=payroll,
                   json={**rates, "shift_hours": "10"})
    assert r.status_code == 200 and r.json()["shift_hours"] == "10.00"

    jan_month(sundar)
    jan_month(ramesh)
    s = client.get(f"/admin/salary/{sundar}/2026/1", headers=payroll).json()
    assert s["config"]["shift_hours"] == "10.00"
    days = {d["day"]: d for d in s["days"]}
    # 9.5 h is now under a shift: all overtime. 9 h overnight too.
    assert (days["2026-01-05"]["shifts"], Decimal(days["2026-01-05"]["overtime_hours"])) \
        == (0, Decimal("9.5"))
    assert days["2026-01-07"]["shifts"] == 0
    # Others keep 8 h
    o = client.get(f"/admin/salary/{ramesh}/2026/1", headers=payroll).json()
    assert o["summary"]["shifts"] == 5

    # Attendance history splits regular / overtime at the same shift length
    # (history starts on the day the employee was created: today in tests)
    today = local_today()
    add(sundar, ("IN", today, 0, 0), ("OUT", today, 9, 30))
    h = client.get(f"/admin/attendance/{sundar}/history?from={today}&to={today}",
                   headers=payroll).json()
    assert h["regular_hours_per_day"] == 10
    assert (h["days"][0]["regular_hours"], h["days"][0]["overtime_hours"]) == (9.5, 0)


@pytest.mark.parametrize("bad", ["0", "0.5", "25", "8.555", "abc"])
def test_invalid_shift_hours_rejected(client, payroll, bad):
    sundar = uid("A. Sundar Raj")
    rates = next(e["config"] for e in client.get("/admin/salary/employees", headers=payroll).json()
                 if e["user_id"] == sundar)
    r = client.put(f"/admin/salary/employees/{sundar}/config", headers=payroll,
                   json={**rates, "shift_hours": bad})
    assert r.status_code == 422, r.text
