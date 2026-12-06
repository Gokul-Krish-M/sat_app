"""Monthly attendance sheet: export layout and CSV import (services/attendance_csv.py)."""

import calendar
import csv
import io
import json
from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.core.config import get_settings
from app.db import SessionLocal
from app.models import AttendanceEvent, Holiday, SalaryConfig, User
from app.services.attendance import local_today
from app.services.attendance_csv import IMPORT_MARK, SheetError, header, parse_time
from tests.conftest import PASSWORD, login, make_employee

LAST = (local_today().replace(day=1) - timedelta(days=1))  # a whole month in the past
Y, M = LAST.year, LAST.month
N_DAYS = calendar.monthrange(Y, M)[1]


def sheet(*rows: dict, n_days: int = N_DAYS, extra_rows=()) -> bytes:
    """rows: {"NAMES": ..., 3: ("9:00 am", "6:00 pm", "9.00"), ...}"""
    head = header(n_days)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(head)
    for r in rows:
        line = [""] * len(head)
        line[0] = r["NAMES"]
        for d, vals in r.items():
            if d == "NAMES":
                continue
            i = head.index(f"{d} in")
            for k, v in enumerate(vals):
                line[i + k] = v
        w.writerow(line)
    for r in extra_rows:
        w.writerow(r)
    return out.getvalue().encode()


def upload(client, admin, data: bytes, apply=False, create_missing=False, year=Y, month=M,
           fixes=None):
    return client.post("/admin/reports/attendance-import", headers=admin,
                       data={"year": str(year), "month": str(month), "apply": str(apply).lower(),
                             "create_missing": str(create_missing).lower(),
                             "fixes": json.dumps(fixes or [])},
                       files={"file": ("attendance.csv", data, "text/csv")})


def events(uid):
    with SessionLocal() as db:
        return [(e.type, e.ts, e.device_owner_name) for e in db.query(AttendanceEvent)
                .filter_by(user_id=uid).order_by(AttendanceEvent.ts)]


def local(ts: datetime) -> datetime:
    return ts.replace(tzinfo=UTC).astimezone(get_settings().tz)


def utc(day: date, hh: int, mm: int) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=get_settings().tz).astimezone(
        UTC).replace(tzinfo=None)


def export_rows(client, admin, year=Y, month=M):
    r = client.get(f"/admin/reports/attendance.csv?year={year}&month={month}", headers=admin)
    assert r.status_code == 200, r.text
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))


def add_rates(uid, shift_hours=8):
    with SessionLocal() as db:
        db.add(SalaryConfig(user_id=uid, daily_wage=500, transport=0, ot_rate=60,
                            shift_hours=shift_hours))
        db.commit()


@pytest.fixture
def asha(client, admin):
    return make_employee(client, admin, "9000000001", "A. Asha Devi", enroll_face=False)


# ---------------------------------------------------------------- times


def test_time_formats():
    assert parse_time("7:00 pm") == [19 * 60]
    assert parse_time("7:05 AM") == [7 * 60 + 5]
    assert parse_time("12:30 am") == [30]
    assert parse_time("12:30 pm") == [12 * 60 + 30]
    assert parse_time("19:00") == [19 * 60]
    assert parse_time("21:14:00") == [21 * 60 + 14]
    assert parse_time("07:10") == [7 * 60 + 10, 19 * 60 + 10]  # no am/pm: either
    assert parse_time("7.30 p.m.") == [19 * 60 + 30]
    for bad in ("25:00", "7:75", "13:00 pm", "abc", "7"):
        with pytest.raises(SheetError):
            parse_time(bad)


# ---------------------------------------------------------------- import


def test_preview_changes_nothing_then_import(client, admin, asha):
    data = sheet({"NAMES": "A.ASHA DEVI",  # spacing / punctuation / case don't matter
                  1: ("10:55 am", "9:30 pm", "10.58"),  # 10.58 h: 1 shift + 2.58 OT
                  2: ("6:40 pm", "7:00 am", "12.33"),  # night shift: out next morning
                  3: ("07:00", "7:00 pm", "12.00"),
                  4: ("4:00 pm", "9:15 pm", "5.25"),  # short day: all overtime
                  5: ("9:00 am", "", "0.00")})  # forgot to clock out
    r = upload(client, admin, data)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied"] is False and body["days"] == 5
    row = body["rows"][0]
    assert (row["status"], row["emp_code"], row["days"], row["shifts"]) == (
        "matched", "EMP001", 5, 3)
    assert (row["hours"], row["overtime"]) == ("40.16", "16.16")
    assert row["warnings"] == ["Day 5: no clock-out"]
    assert events(asha) == []

    r = upload(client, admin, data, apply=True)
    assert r.status_code == 200 and r.json()["applied"] is True
    evs = events(asha)
    assert len(evs) == 9 and all(owner == IMPORT_MARK for _, _, owner in evs)
    night_in, night_out = evs[2][1], evs[3][1]
    assert (local(night_in).day, local(night_in).hour, local(night_in).minute) == (2, 18, 40)
    assert local(night_out).date() == date(Y, M, 3) and local(night_out).hour == 7

    # The salary uses it: same figures as the preview
    add_rates(asha)
    slip = client.get(f"/admin/salary/{asha}/{Y}/{M}", headers=admin)
    assert slip.status_code == 200, slip.text
    summ = slip.json()["summary"]
    assert (summ["shifts"], summ["missing_out_days"]) == (3, 1)
    assert summ["overtime_hours"] == "16.16"

    # History shows the days even though Asha was added to the app later
    h = client.get(f"/admin/attendance/{asha}/history?from={date(Y, M, 1)}"
                   f"&to={date(Y, M, 5)}", headers=admin).json()
    assert len(h["days"]) == 5


def test_reimport_replaces_the_month(client, admin, asha):
    upload(client, admin, sheet({"NAMES": "A. Asha Devi", 1: ("9:00 am", "6:00 pm", "9.00"),
                                 2: ("9:00 am", "6:00 pm", "9.00")}), apply=True)
    upload(client, admin, sheet({"NAMES": "A. Asha Devi", 1: ("10:00 am", "6:00 pm", "8.00")}),
           apply=True)
    evs = events(asha)
    assert [(t, local(ts).day, local(ts).hour) for t, ts, _ in evs] == [
        ("IN", 1, 10), ("OUT", 1, 18)]


def test_app_checkins_are_kept_and_win(client, admin, asha):
    with SessionLocal() as db:
        for typ, hh in (("IN", 9), ("OUT", 17)):
            db.add(AttendanceEvent(user_id=asha, clocked_by_id=asha, device_pk=1,
                                   device_owner_name="own", type=typ, status="accepted",
                                   ts=utc(date(Y, M, 2), hh, 0)))
        db.commit()
    r = upload(client, admin, sheet({"NAMES": "A. Asha Devi",
                                     1: ("9:00 am", "6:00 pm", "9.00"),
                                     2: ("8:00 am", "8:00 pm", "12.00")}), apply=True)
    row = r.json()["rows"][0]
    assert row["days"] == 1
    assert row["warnings"] == ["Day 2: already has check-ins from the app, skipped"]
    owners = [o for _, _, o in events(asha)]
    assert owners.count("own") == 2 and owners.count(IMPORT_MARK) == 2

    # A re-import never deletes the app check-ins
    upload(client, admin, sheet({"NAMES": "A. Asha Devi"}), apply=True)
    assert [o for _, _, o in events(asha)] == ["own", "own"]


def test_unknown_names_are_reported_or_added(client, admin, asha):
    data = sheet({"NAMES": "RAMLAL", 1: ("7:00 am", "7:00 pm", "12.00")},
                 {"NAMES": "A. Asha Devi"},
                 extra_rows=[[""] * 6 + ["national holiday"], ["", "", "Ramlal leave"]])
    rows = upload(client, admin, data).json()["rows"]
    assert [(r["name"], r["status"]) for r in rows] == [
        ("RAMLAL", "not_found"), ("A. Asha Devi", "matched")]
    upload(client, admin, data, apply=True)
    with SessionLocal() as db:
        assert db.query(User).filter_by(name="RAMLAL").count() == 0

    r = upload(client, admin, data, apply=True, create_missing=True).json()
    ramlal = r["rows"][0]
    assert ramlal["status"] == "new" and ramlal["emp_code"] == "EMP002"
    with SessionLocal() as db:
        u = db.query(User).filter_by(name="RAMLAL").one()
        assert u.has_phone is False and u.mobile is None and u.password_hash is None
        uid = u.id
    assert len(events(uid)) == 2
    # Second import of the same sheet finds Ramlal: no second employee
    r = upload(client, admin, data, apply=True, create_missing=True).json()
    assert r["rows"][0]["status"] == "matched"


def test_same_name_twice_and_employee_number(client, admin, asha):
    make_employee(client, admin, "9000000002", "A ASHA DEVI", enroll_face=False)  # same name
    rows = upload(client, admin, sheet({"NAMES": "A Asha Devi"},
                                       {"NAMES": "EMP002", 1: ("9:00", "17:00", "8.00")})
                  ).json()["rows"]
    assert rows[0]["status"] == "ambiguous"
    assert (rows[1]["status"], rows[1]["emp_code"], rows[1]["days"]) == ("matched", "EMP002", 1)


def test_sheet_problems(client, admin, asha):
    assert upload(client, admin, b"hello,world\n1,2\n").status_code == 422
    assert upload(client, admin, b"NAMES,foo\nAsha,1\n").status_code == 422
    # Day 31 in a 30-day month, a bad time, out without in, mismatching diff
    data = sheet({"NAMES": "A. Asha Devi", 1: ("9:00 am", "abc", "8.00"),
                  2: ("", "6:00 pm", "0.00"), 3: ("9:00 am", "5:00 pm", "10.00"),
                  4: ("", "", "12.00"),
                  32: ("9:00 am", "5:00 pm", "8.00")}, n_days=32)
    body = upload(client, admin, data).json()
    assert body["warnings"] and "32" in body["warnings"][0]
    w = body["rows"][0]["warnings"]
    assert w[0] == "Day 1: 'abc' is not a time, skipped"
    assert w[1] == "Day 2: clock-out 6:00 pm without a clock-in, skipped"
    assert w[2].startswith("Day 3: 9:00 am to 5:00 pm is 8.00 h but diff says 10.00")
    assert w[3] == "Day 4: 12.00 hours but no in/out times, skipped (add the times to import it)"
    assert body["rows"][0]["days"] == 1


def test_no_future_days(client, admin, asha):
    today = local_today()
    data = sheet({"NAMES": "A. Asha Devi", today.day: ("9:00 am", "6:00 pm", "9.00")},
                 n_days=calendar.monthrange(today.year, today.month)[1])
    row = upload(client, admin, data, year=today.year, month=today.month).json()["rows"][0]
    assert row["days"] == 0 and "today or later" in row["warnings"][0]


def test_employees_cannot_import(client, admin, asha):
    emp, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    assert upload(client, emp, sheet({"NAMES": "x"})).status_code == 403


# ---------------------------------------------------------------- export


def test_export_layout_and_round_trip(client, admin, asha):
    first_sunday = next(d for d in range(1, 8) if date(Y, M, d).weekday() == 6)
    with SessionLocal() as db:
        db.add(Holiday(day=date(Y, M, 2), name="Pongal"))
        db.commit()
    upload(client, admin, sheet({"NAMES": "A. Asha Devi",
                                 1: ("10:55 am", "9:30 pm", "10.58"),
                                 2: ("6:40 pm", "7:00 am", "12.33"),
                                 4: ("4:00 pm", "9:15 pm", "5.25"),
                                 5: ("9:00 am", "", "")}), apply=True)
    rows = export_rows(client, admin)
    head = rows[0]
    assert len(head) == 1 + 5 * N_DAYS + 4 and head == header(N_DAYS)
    asha_row = rows[1]
    assert asha_row[0] == "A. Asha Devi"
    assert asha_row[1:11] == ["10:55 am", "9:30 pm", "10.58", "1.00", "2.58",
                              "6:40 pm", "7:00 am", "12.33", "1.00", "4.33"]
    assert asha_row[11:16] == ["", "", "0.00", "0.00", "0.00"]
    assert asha_row[16:21] == ["4:00 pm", "9:15 pm", "5.25", "0.00", "5.25"]
    assert asha_row[21:26] == ["9:00 am", "", "0.00", "0.00", "0.00"]
    assert asha_row[-4:] == ["No clock-out on 5", "28.16", "2.00", "12.16"]
    footer = rows[-1]
    assert footer[0] == "" and footer[-4:] == ["TOTAL:", "28.16", "2.00", "12.16"]
    assert footer[head.index("2 in")] == "Pongal"
    assert footer[head.index(f"{first_sunday} in")] in ("SUNDAY", "Pongal")

    # Importing the exported file gives the same attendance
    before = events(asha)
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    upload(client, admin, buf.getvalue().encode("utf-8"), apply=True)
    assert [(t, ts) for t, ts, _ in events(asha)] == [(t, ts) for t, ts, _ in before]


def test_export_uses_each_employees_shift_hours(client, admin, asha):
    add_rates(asha, shift_hours=12)
    upload(client, admin, sheet({"NAMES": "A. Asha Devi", 1: ("7:00 am", "7:00 pm", "12.00"),
                                 2: ("7:00 am", "5:00 pm", "10.00")}), apply=True)
    row = export_rows(client, admin)[1]
    assert row[4:6] == ["1.00", "0.00"] and row[9:11] == ["0.00", "10.00"]


def test_export_needs_a_valid_month(client, admin):
    future = local_today().replace(day=28) + timedelta(days=10)
    assert client.get(f"/admin/reports/attendance.csv?year={future.year}&month={future.month}",
                      headers=admin).status_code == 422
    assert client.get("/admin/reports/attendance.csv?year=2026&month=13",
                      headers=admin).status_code == 422


def test_flagged_days_can_be_fixed_in_the_app(client, admin, asha):
    data = sheet({"NAMES": "Someone Else", 1: ("9:00 am", "5:00 pm", "8.00")},
                 {"NAMES": "A. Asha Devi", 1: ("10:15 am", "6:15 pm", "9.00"),  # diff mismatch
                  2: ("", "", "12.00"),  # hours without times
                  3: ("9:00 am", "", ""),  # no clock-out
                  4: ("9:00 am", "5:00 pm", "8.00")})
    row = upload(client, admin, data).json()["rows"][1]
    assert row["index"] == 1 and row["days"] == 3
    assert [(i["day"], i["in_time"], i["out_time"], i["diff"]) for i in row["issues"]] == [
        (1, "10:15 am", "6:15 pm", "9.00"), (2, "", "", "12.00"), (3, "9:00 am", "", "")]
    assert row["issues"][1]["message"].startswith("12.00 hours but no in/out times")

    fixes = [{"row": 1, "day": 1, "in": "10:15 am", "out": "7:15 pm"},
             {"row": 1, "day": 2, "in": "7:00 pm", "out": "7:00 am"},
             {"row": 1, "day": 3, "in": "9:00 am", "out": "6:00 pm"},
             {"row": 1, "day": 4, "in": "", "out": ""}]  # was absent after all
    row = upload(client, admin, data, fixes=fixes).json()["rows"][1]
    assert row["issues"] == [] and row["warnings"] == []
    assert row["fixed"] == [1, 2, 3, 4]
    assert (row["days"], row["hours"]) == (3, "30.00")  # 9 + 12 + 9

    upload(client, admin, data, apply=True, fixes=fixes)
    evs = [(t, local(ts).day, local(ts).hour) for t, ts, _ in events(asha)]
    assert evs == [("IN", 1, 10), ("OUT", 1, 19), ("IN", 2, 19), ("OUT", 3, 7),
                   ("IN", 3, 9), ("OUT", 3, 18)]


def test_bad_fixes_are_refused_or_flagged(client, admin, asha):
    data = sheet({"NAMES": "A. Asha Devi"})
    for bad in ("nope", '{"row": 0}', '[{"row": "0", "day": 1}]', '[{"row": 0, "day": 40}]'):
        r = client.post("/admin/reports/attendance-import", headers=admin,
                        data={"year": str(Y), "month": str(M), "fixes": bad},
                        files={"file": ("a.csv", data, "text/csv")})
        assert r.status_code == 422, bad
    row = upload(client, admin, data, fixes=[{"row": 0, "day": 5, "in": "25:00",
                                              "out": "6:00 pm"}]).json()["rows"][0]
    assert row["issues"][0]["day"] == 5 and "not a time" in row["issues"][0]["message"]
