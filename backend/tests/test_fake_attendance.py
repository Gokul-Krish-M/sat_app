"""scripts/fake_attendance.py: test data that never mixes with real clock-ins."""

import sys

from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import AttendanceEvent
from scripts import fake_attendance
from tests.conftest import make_employee


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["fake_attendance", *args])
    fake_attendance.main()


def count(uid, fake_only=False):
    with SessionLocal() as db:
        q = select(func.count(AttendanceEvent.id)).where(AttendanceEvent.user_id == uid)
        if fake_only:
            q = q.where(AttendanceEvent.device_owner_name == fake_attendance.MARK)
        return db.scalar(q)


def test_adds_marked_events_and_clear_removes_only_those(client, admin, monkeypatch):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    code = next(u["emp_code"] for u in client.get("/admin/employees", headers=admin).json()
                if u["id"] == uid)
    run(monkeypatch, code, "2026-01-01", "2026-01-31")
    n = count(uid)
    assert 30 <= n <= 62 and count(uid, fake_only=True) == n
    # Running again skips the days that already have attendance
    run(monkeypatch, code, "2026-01-01", "2026-01-31")
    assert count(uid) == n
    run(monkeypatch, code, "--clear")
    assert count(uid) == 0
