import csv
import io
from datetime import date, timedelta

from app.db import SessionLocal
from app.models import AttendanceEvent
from tests.conftest import clock, enroll, face, get_challenge, login, make_employee, send_clock


def age_events(seconds=120):
    """Push existing events back in time so the double-tap cooldown doesn't block."""
    with SessionLocal() as db:
        for e in db.query(AttendanceEvent):
            e.ts -= timedelta(seconds=seconds)
        db.commit()


# ---------- auth & roles ----------


def test_employee_cannot_use_admin_endpoints(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    emp, _ = login(client, "9000000001", "secret12", "asha-phone")
    assert client.get("/admin/employees", headers=emp).status_code == 403
    assert client.post("/admin/employees/1/enroll", headers=emp,
                       files=[("photos", face("x"))] * 3).status_code == 403
    assert client.get("/admin/reports/attendance.csv?year=2026&month=1",
                      headers=emp).status_code == 403


def test_any_phone_logs_in_but_only_the_own_phone_clocks(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    make_employee(client, admin, "9000000002", "Bala")
    asha, data = login(client, "9000000001", "secret12", "asha-phone")
    assert data["can_clock"] is True and data["clock_note"] == ""
    assert clock(client, asha, "Asha").json()["accepted"] is True

    # Bala logs in on Asha's phone: allowed, can view, can't clock
    bala, data = login(client, "9000000002", "secret12", "asha-phone")
    assert data["can_clock"] is False and "registered to another employee" in data["clock_note"]
    assert "Asha" not in data["clock_note"]
    assert client.get("/attendance/me/history", headers=bala).status_code == 200
    r = get_challenge(client, bala)
    assert r.status_code == 403 and "own registered phone" in r.json()["detail"]
    # ...and that didn't take the phone from Asha, or register a phone for Bala
    assert client.get("/auth/me", headers=asha).json()["can_clock"] is True
    phones = client.get("/admin/devices", headers=admin).json()
    assert {p["owner_name"] for p in phones} >= {"Asha"} and "Bala" not in {
        p["owner_name"] for p in phones}

    # Asha on a second phone: can log in and view, clocks only on her own
    asha2, data = login(client, "9000000001", "secret12", "asha-phone-2")
    assert data["can_clock"] is False and "not your registered phone" in data["clock_note"]
    assert get_challenge(client, asha2).status_code == 403
    assert len(client.get("/admin/devices", headers=admin).json()) == 2  # admin + Asha

    # Bala's own first phone registers to him
    bala2, data = login(client, "9000000002", "secret12", "bala-phone")
    assert data["can_clock"] is True
    assert get_challenge(client, bala2).status_code == 200


def test_reset_phone_moves_clock_in_to_the_new_one(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    _, data = login(client, "9000000001", "secret12", "asha-phone")
    login(client, "9000000001", "secret12", "asha-new-phone")  # view only for now
    client.delete(f"/admin/devices/{data['device']['id']}", headers=admin)
    new, data = login(client, "9000000001", "secret12", "asha-new-phone")
    assert data["can_clock"] is True
    assert get_challenge(client, new).status_code == 200


def test_device_reset_invalidates_token_and_allows_new_phone(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    emp, data = login(client, "9000000001", "secret12", "asha-phone")
    assert client.delete(f"/admin/devices/{data['device']['id']}", headers=admin).status_code == 204
    assert client.get("/auth/me", headers=emp).status_code == 401
    login(client, "9000000001", "secret12", "asha-new-phone")


def test_enroll_rejects_photo_without_face(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    r = client.post(f"/admin/employees/{uid}/enroll", headers=admin,
                    files=[("photos", face("Asha;e1")), ("photos", ("x.jpg", b"blank", "image/jpeg")),
                           ("photos", face("Asha;e3"))])
    assert r.status_code == 422 and "Photo 2" in r.json()["detail"]


# ---------- clock in/out on own phone ----------


def test_clock_in_out_own_phone(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    emp, _ = login(client, "9000000001", "secret12", "asha-phone")

    r = clock(client, emp, "Asha", lat="12.97", lng="77.59", accuracy_m="10")
    assert r.status_code == 200 and r.json()["accepted"] and r.json()["type"] == "IN"

    # Double tap is blocked
    assert clock(client, emp, "Asha").status_code == 429

    age_events()
    r = clock(client, emp, "Asha")
    assert r.json()["accepted"] and r.json()["type"] == "OUT"

    with SessionLocal() as db:
        first = db.query(AttendanceEvent).order_by(AttendanceEvent.id).first()
        assert (first.lat, first.lng, first.accuracy_m) == (12.97, 77.59, 10.0)


def test_wrong_face_is_rejected_and_logged(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    emp, _ = login(client, "9000000001", "secret12", "asha-phone")
    r = clock(client, emp, "Someone Else")
    assert r.status_code == 200 and r.json()["accepted"] is False
    emps = client.get("/admin/employees", headers=admin).json()
    asha = next(u for u in emps if u["mobile"] == "9000000001")
    events = client.get(f"/admin/attendance/{asha['id']}/events", headers=admin).json()
    assert events[0]["status"] == "rejected" and events[0]["selfie_url"]
    assert client.get(events[0]["selfie_url"], headers=admin).status_code == 200


def test_no_face_in_photo(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    emp, _ = login(client, "9000000001", "secret12", "asha-phone")
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, ("x.jpg", b"blank", "image/jpeg"), [])
    assert r.status_code == 422 and "No face" in r.json()["detail"]


# ---------- shared phones for staff without a phone ----------


def test_shared_phone_flow(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    nophone = make_employee(client, admin, None, "Chitra", has_phone=False)
    owner, data = login(client, "9000000001", "secret12", "asha-phone")

    # Not shared yet -> blocked
    assert client.get("/attendance/shared/staff", headers=owner).status_code == 403
    assert clock(client, owner, "Chitra", for_user_id=nophone).status_code == 403

    client.patch(f"/admin/devices/{data['device']['id']}", json={"is_shared": True}, headers=admin)
    staff = client.get("/attendance/shared/staff", headers=owner).json()
    assert [s["name"] for s in staff] == ["Chitra"]
    assert client.get(f"/users/{nophone}/photo", headers=owner).status_code == 200

    # The phone owner's face can't clock in for Chitra
    r = clock(client, owner, "Asha", for_user_id=nophone)
    assert r.json()["accepted"] is False

    r = clock(client, owner, "Chitra", for_user_id=nophone)
    assert r.json()["accepted"] and r.json()["employee_name"] == "Chitra"

    day = client.get("/admin/attendance", headers=admin).json()
    row = next(x for x in day["rows"] if x["name"] == "Chitra")
    assert row["status"] == "still_in"
    assert row["in_device_owner"] == "Asha" and row["in_via_other_phone"] is True


def test_shared_phone_cannot_clock_in_staff_with_phone(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    bala = make_employee(client, admin, "9000000002", "Bala")
    owner, data = login(client, "9000000001", "secret12", "asha-phone")
    client.patch(f"/admin/devices/{data['device']['id']}", json={"is_shared": True}, headers=admin)
    r = clock(client, owner, "Bala", for_user_id=bala)
    assert r.status_code == 403


# ---------- admin views & CSV ----------


def test_day_summary_and_csv(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    make_employee(client, admin, "9000000002", "Bala")
    emp, _ = login(client, "9000000001", "secret12", "asha-phone")
    clock(client, emp, "Asha")
    age_events(3 * 3600)  # IN three hours ago
    clock(client, emp, "Asha")  # OUT now

    day = client.get("/admin/attendance", headers=admin).json()
    assert (day["present"], day["absent"]) == (1, 1)
    asha = next(x for x in day["rows"] if x["name"] == "Asha")
    assert asha["status"] == "present" and 2.9 < asha["hours"] < 3.1

    d = date.fromisoformat(day["date"])
    r = client.get(f"/admin/reports/attendance.csv?year={d.year}&month={d.month}", headers=admin)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][:6] == ["NAMES", "1 in", "1 out", "1 diff", "1 shift", "1 overtime"]
    assert rows[0][-4:] == ["REMARK", "TOTAL HOURS", "TOTAL SHIFT", "TOTAL OVERTIME"]
    by_name = {r[0]: r for r in rows[1:]}
    col = rows[0].index(f"{d.day} diff")
    assert 2.9 < float(by_name["Asha"][col]) < 3.1
    assert by_name["Asha"][col + 1:col + 3] == ["0.00", by_name["Asha"][col]]  # short day: all OT
    assert by_name["Bala"][col - 2:col + 3] == ["", "", "0.00", "0.00", "0.00"]
    assert rows[-1][0] == "" and rows[-1][-4] == "TOTAL:"


def test_remove_employee_deletes_face_data(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    assert client.delete(f"/admin/employees/{uid}", headers=admin).status_code == 204
    emps = client.get("/admin/employees", headers=admin).json()
    asha = next(u for u in emps if u["id"] == uid)
    assert asha["active"] is False and asha["enrolled"] is False


def test_restore_removed_employee_end_to_end(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    asha, _ = login(client, "9000000001", "secret12", "asha-phone")
    assert clock(client, asha, "Asha").json()["accepted"] is True
    emp_code = client.get("/admin/employees", headers=admin).json()[-1]["emp_code"]
    assert client.delete(f"/admin/employees/{uid}", headers=admin).status_code == 204
    assert client.post("/auth/login", json={"mobile": "9000000001", "password": "secret12",
                                            "device_id": "asha-phone"}).status_code != 200

    r = client.post(f"/admin/employees/{uid}/restore", headers=admin, json={})
    assert r.status_code == 200, r.text
    back = r.json()
    assert back["active"] is True and back["enrolled"] is False
    assert back["emp_code"] == emp_code and back["mobile"] == "9000000001"
    # Tokens from before the removal stay dead
    assert client.get("/attendance/me/history", headers=asha).status_code == 401
    # Same password; a new phone becomes their registered phone
    asha, data = login(client, "9000000001", "secret12", "asha-new-phone")
    assert data["can_clock"] is True
    # Face must be enrolled again before clocking in
    r = clock(client, asha, "Asha")
    assert not (r.status_code == 200 and r.json().get("accepted"))
    assert enroll(client, admin, uid, "Asha").status_code == 200
    age_events()
    assert clock(client, asha, "Asha").json()["accepted"] is True
    # Attendance from before the removal is still there
    hist = client.get(f"/admin/attendance/{uid}/history", headers=admin)
    assert hist.status_code == 200


def test_restore_rules(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    # Not removed: nothing to restore
    assert client.post(f"/admin/employees/{uid}/restore", headers=admin,
                       json={}).status_code == 409
    client.delete(f"/admin/employees/{uid}", headers=admin)
    # A new number that someone else already uses
    make_employee(client, admin, "9000000003", "Bala", enroll_face=False)
    r = client.post(f"/admin/employees/{uid}/restore", headers=admin,
                    json={"mobile": "9000000003"})
    assert r.status_code == 409 and "Bala" in r.json()["detail"]
    emps = client.get("/admin/employees", headers=admin).json()
    assert next(u for u in emps if u["id"] == uid)["active"] is False
    # Restore with a new number and password
    r = client.post(f"/admin/employees/{uid}/restore", headers=admin,
                    json={"mobile": "9000000002", "password": "newpass12"})
    assert r.status_code == 200 and r.json()["mobile"] == "9000000002"
    login(client, "9000000002", "newpass12", "asha-phone")
    assert client.post("/admin/employees/999/restore", headers=admin,
                       json={}).status_code == 404


# ---------- employee numbers & mobile login ----------


def test_employee_numbers_are_auto_assigned(client, admin):
    make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    make_employee(client, admin, None, "Chitra", has_phone=False, enroll_face=False)
    codes = {u["name"]: u["emp_code"] for u in client.get("/admin/employees", headers=admin).json()}
    assert codes["Asha"] == "EMP001" and codes["Chitra"] == "EMP002"
    # A client-supplied code is ignored
    r = client.post("/admin/employees", headers=admin, json={
        "emp_code": "HACK", "name": "Bala", "mobile": "9000000002", "password": "secret12"})
    assert r.status_code == 201 and r.json()["emp_code"] == "EMP003"


def test_mobile_rules(client, admin):
    def create(**body):
        return client.post("/admin/employees", headers=admin,
                           json={"name": "X", "password": "secret12", **body})

    assert create().status_code == 422  # has phone but no mobile
    assert create(mobile="12345").status_code == 422  # not 10 digits
    r = create(mobile="+91 90000-00001")
    assert r.status_code == 201 and r.json()["mobile"] == "9000000001"
    assert create(mobile="09000000001").status_code == 409  # same number, other format
    # No-phone staff need neither mobile nor password
    r = client.post("/admin/employees", headers=admin, json={"name": "Y", "has_phone": False})
    assert r.status_code == 201 and r.json()["mobile"] is None


def test_login_by_mobile_any_format(client, admin):
    make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    login(client, "+91 90000 00001", "secret12", "asha-phone")
    r = client.post("/auth/login", json={"mobile": "9000000001", "password": "wrong",
                                         "device_id": "asha-phone"})
    assert r.status_code == 401


def test_no_phone_blocks_login_without_resetting(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    emp, data = login(client, "9000000001", "secret12", "asha-phone")

    r = client.patch(f"/admin/employees/{uid}", json={"has_phone": False}, headers=admin)
    assert r.status_code == 200 and r.json()["has_password"] is True
    # Existing session ends and new logins are refused...
    assert client.get("/auth/me", headers=emp).status_code == 401
    r = client.post("/auth/login", json={"mobile": "9000000001", "password": "secret12",
                                         "device_id": "asha-phone"})
    assert r.status_code == 403 and "blocked" in r.json()["detail"]
    # ...but the phone stays registered to her
    assert any(d["owner_user_id"] == uid for d in client.get("/admin/devices", headers=admin).json())

    # Turning it back on restores the old password and the same phone, no reset needed
    r = client.patch(f"/admin/employees/{uid}", json={"has_phone": True}, headers=admin)
    assert r.status_code == 200
    _, again = login(client, "9000000001", "secret12", "asha-phone")
    assert again["device"]["id"] == data["device"]["id"]


def test_admin_phones_cannot_be_shared(client, admin):
    dev = next(d for d in client.get("/admin/devices", headers=admin).json() if d["owner_is_admin"])
    r = client.patch(f"/admin/devices/{dev['id']}", json={"is_shared": True}, headers=admin)
    assert r.status_code == 422
    # Turning it off is always allowed
    assert client.patch(f"/admin/devices/{dev['id']}", json={"is_shared": False},
                        headers=admin).status_code == 200


def test_clock_out_and_back_in_several_times_a_day(client, admin, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "clock_cooldown_seconds", 0)
    make_employee(client, admin, "9000000001", "Asha")
    asha, _ = login(client, "9000000001", "secret12", "asha-phone")
    status = client.get("/attendance/me/status", headers=asha).json()
    assert status == {"clocked_in": False, "next_type": "IN", "since": None}

    types = [clock(client, asha, "Asha").json()["type"] for _ in range(5)]
    assert types == ["IN", "OUT", "IN", "OUT", "IN"]  # out for an errand, back, again
    status = client.get("/attendance/me/status", headers=asha).json()
    assert status["clocked_in"] is True and status["next_type"] == "OUT"
    assert status["since"] is not None
    today = client.get("/attendance/me/today", headers=asha).json()
    assert [e["type"] for e in today] == types

    assert clock(client, asha, "Asha").json()["type"] == "OUT"
    assert client.get("/attendance/me/status", headers=asha).json()["clocked_in"] is False
