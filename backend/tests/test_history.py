"""Working hours, regular hours, overtime, and day/month history (admin and employee)."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.core.config import get_settings
from app.db import SessionLocal
from app.models import AttendanceEvent, User
from app.services.attendance import local_today
from tests.conftest import PASSWORD, login, make_employee


def at(day: date, hh: int, mm: int = 0) -> datetime:
    """Company-local wall time -> naive UTC (how events are stored)."""
    local = datetime.combine(day, time(hh, mm), tzinfo=get_settings().tz)
    return local.astimezone(UTC).replace(tzinfo=None)


def add_events(user_id: int, day: date, *times: tuple[str, int, int]):
    with SessionLocal() as db:
        for typ, hh, mm in times:
            db.add(AttendanceEvent(user_id=user_id, clocked_by_id=user_id, device_pk=1,
                                   device_owner_name="own", type=typ, status="accepted",
                                   ts=at(day, hh, mm)))
        db.commit()


def joined(user_id: int, days_ago: int):
    with SessionLocal() as db:
        db.get(User, user_id).created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(
            days=days_ago)
        db.commit()


@pytest.fixture
def two(client, admin):
    """Asha and Bala, both with a phone, joined 40 days ago."""
    asha = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    bala = make_employee(client, admin, "9000000002", "Bala", enroll_face=False)
    joined(asha, 40)
    joined(bala, 40)
    emp, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    return asha, bala, emp


def days_ago(n: int) -> date:
    return local_today() - timedelta(days=n)


# ---------------- hours, regular, overtime ----------------


def test_overtime_lunch_break_short_day_and_still_in(client, admin, two):
    asha, _, _ = two
    d1, d2, d3, d4 = days_ago(4), days_ago(3), days_ago(2), days_ago(1)
    add_events(asha, d1, ("IN", 9, 0), ("OUT", 19, 30))  # 10.5 h -> 8 + 2.5 OT
    add_events(asha, d2, ("IN", 9, 0), ("OUT", 13, 0), ("IN", 14, 0), ("OUT", 18, 0))  # 8 h
    add_events(asha, d3, ("IN", 10, 0), ("OUT", 14, 0))  # 4 h, no OT
    add_events(asha, d4, ("IN", 9, 0))  # forgot to clock out

    h = client.get(f"/admin/attendance/{asha}/history?from={d1}&to={d4}", headers=admin).json()
    by_day = {x["date"]: x for x in h["days"]}
    assert [x["date"] for x in h["days"]] == [str(d4), str(d3), str(d2), str(d1)]  # newest first

    r = by_day[str(d1)]
    assert (r["hours"], r["regular_hours"], r["overtime_hours"], r["status"]) == \
        (10.5, 8.0, 2.5, "present")
    assert r["in_time"].startswith(f"{d1}T09:00") and r["out_time"].startswith(f"{d1}T19:30")
    assert (by_day[str(d2)]["hours"], by_day[str(d2)]["overtime_hours"]) == (8.0, 0.0)
    assert by_day[str(d2)]["out_time"].startswith(f"{d2}T18:00")  # last OUT of the day
    assert (by_day[str(d3)]["regular_hours"], by_day[str(d3)]["overtime_hours"]) == (4.0, 0.0)
    assert by_day[str(d4)]["status"] == "still_in" and by_day[str(d4)]["hours"] is None

    assert (h["days_present"], h["days_absent"]) == (4, 0)
    assert (h["total_hours"], h["regular_hours"], h["overtime_hours"]) == (22.5, 20.0, 2.5)
    assert h["regular_hours_per_day"] == 8.0


def test_regular_hours_are_configurable(client, admin, two, monkeypatch):
    asha, _, _ = two
    monkeypatch.setattr(get_settings(), "regular_hours_per_day", 6.0)
    d = days_ago(1)
    add_events(asha, d, ("IN", 9, 0), ("OUT", 17, 0))
    day = client.get(f"/admin/attendance/{asha}/history?from={d}&to={d}", headers=admin).json()
    assert (day["days"][0]["regular_hours"], day["days"][0]["overtime_hours"]) == (6.0, 2.0)


def test_admin_day_summary_has_hours_columns_and_totals(client, admin, two):
    asha, bala, _ = two
    d = days_ago(1)
    add_events(asha, d, ("IN", 9, 0), ("OUT", 19, 0))  # 10 h
    add_events(bala, d, ("IN", 9, 0), ("OUT", 15, 0))  # 6 h
    s = client.get(f"/admin/attendance?day={d}", headers=admin).json()
    rows = {r["name"]: r for r in s["rows"]}
    assert (rows["Asha"]["regular_hours"], rows["Asha"]["overtime_hours"]) == (8.0, 2.0)
    assert (rows["Bala"]["regular_hours"], rows["Bala"]["overtime_hours"]) == (6.0, 0.0)
    assert (s["total_hours"], s["overtime_hours"]) == (16.0, 2.0)
    text = client.get(f"/admin/reports/attendance.csv?year={d.year}&month={d.month}",
                      headers=admin).content.decode("utf-8-sig")
    asha_row = next(line for line in text.splitlines() if line.startswith("Asha,"))
    assert f"9:00 am,7:00 pm,10.00,1.00,2.00" in asha_row


def test_history_skips_days_before_joining_and_future(client, admin, two):
    asha, _, _ = two
    joined(asha, 2)  # joined 2 days ago
    h = client.get(f"/admin/attendance/{asha}/history?from={days_ago(10)}"
                   f"&to={local_today() + timedelta(days=5)}", headers=admin).json()
    assert [x["date"] for x in h["days"]] == [str(days_ago(0)), str(days_ago(1)), str(days_ago(2))]
    assert h["days_absent"] == 3


def test_history_default_range_is_this_month(client, admin, two):
    asha, _, emp = two
    h = client.get(f"/admin/attendance/{asha}/history", headers=admin).json()
    assert h["from_date"] == str(local_today().replace(day=1))
    assert h["to_date"] == str(local_today())
    assert client.get("/attendance/me/history", headers=emp).json()["from_date"] == h["from_date"]


def test_history_range_validation(client, admin, two):
    asha, _, emp = two
    bad = [f"from={days_ago(1)}&to={days_ago(5)}",  # to before from
           f"from={days_ago(400)}&to={days_ago(0)}",  # over 366 days
           "from=2026-13-01"]  # not a date
    for q in bad:
        assert client.get(f"/admin/attendance/{asha}/history?{q}", headers=admin).status_code == 422
        assert client.get(f"/attendance/me/history?{q}", headers=emp).status_code == 422
    assert client.get("/admin/attendance/9999/history", headers=admin).status_code == 404


# ---------------- employee sees only their own data ----------------


def test_employee_history_is_their_own(client, admin, two):
    asha, bala, emp = two
    d = days_ago(1)
    add_events(asha, d, ("IN", 9, 0), ("OUT", 18, 0))
    add_events(bala, d, ("IN", 8, 0), ("OUT", 20, 0))
    h = client.get(f"/attendance/me/history?from={d}&to={d}", headers=emp).json()
    assert (h["user_id"], h["name"]) == (asha, "Asha")
    assert (h["days"][0]["hours"], h["days"][0]["overtime_hours"]) == (9.0, 1.0)
    # Trying to point it at Bala is ignored: still Asha's own data
    for q in (f"user_id={bala}", f"for_user_id={bala}", f"id={bala}"):
        h = client.get(f"/attendance/me/history?from={d}&to={d}&{q}", headers=emp).json()
        assert h["user_id"] == asha and h["days"][0]["hours"] == 9.0


def test_employee_day_view_shows_only_own_events(client, admin, two):
    asha, bala, emp = two
    d = days_ago(1)
    add_events(asha, d, ("IN", 9, 0), ("OUT", 18, 0))
    add_events(bala, d, ("IN", 8, 0))
    ev = client.get(f"/attendance/me/day?day={d}&user_id={bala}", headers=emp).json()
    assert [(e["type"], e["ts"][11:16]) for e in ev] == [("IN", "09:00"), ("OUT", "18:00")]
    assert all(e["selfie_url"] is None and e["distance"] is None for e in ev)


def test_employee_cannot_reach_admin_attendance_views(client, admin, two):
    asha, bala, emp = two
    d = days_ago(1)
    for path in (f"/admin/attendance/{bala}/history", f"/admin/attendance/{asha}/history",
                 f"/admin/attendance?day={d}", f"/admin/attendance/{bala}/events?day={d}",
                 f"/admin/reports/attendance.csv?year={d.year}&month={d.month}"):
        assert client.get(path, headers=emp).status_code == 403, path


def test_history_requires_login(client):
    assert client.get("/attendance/me/history").status_code == 401
    assert client.get("/attendance/me/day?day=2026-01-01").status_code == 401


def test_deactivated_employee_loses_access_but_admin_keeps_history(client, admin, two):
    asha, _, emp = two
    d = days_ago(1)
    add_events(asha, d, ("IN", 9, 0), ("OUT", 18, 0))
    client.patch(f"/admin/employees/{asha}", json={"active": False}, headers=admin)
    assert client.get("/attendance/me/history", headers=emp).status_code == 401
    h = client.get(f"/admin/attendance/{asha}/history?from={d}&to={d}", headers=admin).json()
    assert h["days"][0]["hours"] == 9.0
