"""Liveness on/off and office geo-fencing (services/clock_rules.py, api/offices.py)."""

from datetime import timedelta

import pytest

from app.db import SessionLocal
from app.models import AttendanceEvent
from app.services.clock_rules import distance_m
from tests.conftest import PASSWORD, clock, face, get_challenge, login, make_employee, send_clock

OFFICE = {"name": "Main office", "lat": 11.0168, "lng": 76.9558, "radius_m": 100}
# ~55 m and ~1.1 km north of the office (1 degree of latitude ~ 111 km)
NEAR = {"lat": "11.0173", "lng": "76.9558"}
FAR = {"lat": "11.0268", "lng": "76.9558"}


def age_events(seconds=120):
    with SessionLocal() as db:
        for e in db.query(AttendanceEvent):
            e.ts -= timedelta(seconds=seconds)
        db.commit()


@pytest.fixture
def asha(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    emp, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    return uid, emp


def set_liveness(client, admin, on: bool):
    r = client.put("/admin/clock-settings", json={"liveness_required": on}, headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- liveness off


def test_liveness_off_clocks_in_with_just_a_photo(client, admin, asha):
    uid, emp = asha
    assert client.get("/admin/clock-settings", headers=admin).json() == {
        "liveness_required": True, "active_offices": 0}  # tests default to on
    set_liveness(client, admin, False)
    ch = get_challenge(client, emp).json()
    assert (ch["action"], ch["frames_required"], ch["location_required"]) == ("none", 0, False)
    r = send_clock(client, emp, ch, face("Asha;c1"), [])
    assert r.json()["accepted"] is True, r.text
    with SessionLocal() as db:
        assert db.query(AttendanceEvent).one().liveness == "none"


def test_liveness_off_still_checks_the_face(client, admin, asha):
    _, emp = asha
    make_employee(client, admin, "9000000002", "Bala")
    set_liveness(client, admin, False)
    r = clock(client, emp, "Bala")  # someone else's face on Asha's phone
    assert r.json()["accepted"] is False and r.json()["message"] == "Face did not match"
    # Frames are refused when none were asked for
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;c2"), [face("Asha;o2")])
    assert r.status_code == 422


def test_turning_liveness_back_on(client, admin, asha):
    _, emp = asha
    set_liveness(client, admin, False)
    assert set_liveness(client, admin, True)["liveness_required"] is True
    ch = get_challenge(client, emp).json()
    assert ch["action"] in ("blink", "smile") and ch["frames_required"] > 0
    # A photo without the live frames is refused again
    assert send_clock(client, emp, ch, face("Asha;c3"), []).status_code == 422


def test_employees_cannot_change_settings_or_offices(client, admin, asha):
    _, emp = asha
    assert client.put("/admin/clock-settings", json={"liveness_required": False},
                      headers=emp).status_code == 403
    assert client.get("/admin/offices", headers=emp).status_code == 403
    assert client.post("/admin/offices", json=OFFICE, headers=emp).status_code == 403


# ---------------------------------------------------------------- offices


def test_office_crud_and_validation(client, admin):
    r = client.post("/admin/offices", json=OFFICE, headers=admin)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    assert r.json() == {**OFFICE, "id": oid, "active": True}
    for bad in ({"lat": 91}, {"lng": -181}, {"radius_m": 5}, {"radius_m": 6000}, {"name": ""}):
        assert client.post("/admin/offices", json={**OFFICE, **bad},
                           headers=admin).status_code == 422, bad
    r = client.put(f"/admin/offices/{oid}", json={**OFFICE, "name": "Factory", "radius_m": 250,
                                                  "active": False}, headers=admin)
    assert (r.json()["name"], r.json()["radius_m"], r.json()["active"]) == ("Factory", 250, False)
    assert client.get("/admin/clock-settings", headers=admin).json()["active_offices"] == 0
    assert client.delete(f"/admin/offices/{oid}", headers=admin).status_code == 204
    assert client.get("/admin/offices", headers=admin).json() == []
    assert client.delete(f"/admin/offices/{oid}", headers=admin).status_code == 404


def test_no_office_means_anywhere(client, admin, asha):
    _, emp = asha
    assert clock(client, emp, "Asha").json()["accepted"] is True  # no location at all


def test_inside_the_office_only(client, admin, asha):
    _, emp = asha
    client.post("/admin/offices", json=OFFICE, headers=admin)
    assert get_challenge(client, emp).json()["location_required"] is True

    r = clock(client, emp, "Asha")  # location off
    assert r.status_code == 422 and "Turn on location" in r.json()["detail"]

    r = clock(client, emp, "Asha", **FAR)
    assert r.status_code == 403
    assert r.json()["detail"] == ("You are 1.1 km from Main office. Clock-in works only "
                                  "within 100 m of an office.")
    with SessionLocal() as db:
        assert db.query(AttendanceEvent).count() == 0  # nothing recorded, no selfie kept

    r = clock(client, emp, "Asha", **NEAR, accuracy_m="10")
    assert r.json()["accepted"] is True
    with SessionLocal() as db:
        e = db.query(AttendanceEvent).one()
        assert (round(e.lat, 4), round(e.lng, 4)) == (11.0173, 76.9558)


def test_gps_accuracy_gives_a_little_slack(client, admin, asha):
    _, emp = asha
    client.post("/admin/offices", json={**OFFICE, "radius_m": 30}, headers=admin)
    # 55 m away, office radius 30 m: allowed only when the fix is +-25 m or worse
    assert clock(client, emp, "Asha", **NEAR, accuracy_m="5").status_code == 403
    assert clock(client, emp, "Asha", **NEAR, accuracy_m="30").json()["accepted"] is True
    age_events()
    # ...but a very rough fix never stretches it by more than 50 m
    assert clock(client, emp, "Asha", **FAR, accuracy_m="5000").status_code == 403


def test_any_of_several_offices(client, admin, asha):
    _, emp = asha
    client.post("/admin/offices", json=OFFICE, headers=admin)
    client.post("/admin/offices", json={**OFFICE, "name": "Factory", "lat": 11.0268},
                headers=admin)
    assert clock(client, emp, "Asha", **FAR).json()["accepted"] is True  # at the factory
    # Inactive offices don't count
    oid = next(o["id"] for o in client.get("/admin/offices", headers=admin).json()
               if o["name"] == "Factory")
    client.put(f"/admin/offices/{oid}", json={**OFFICE, "name": "Factory", "lat": 11.0268,
                                              "active": False}, headers=admin)
    age_events()
    assert clock(client, emp, "Asha", **FAR).status_code == 403


def test_shared_phone_is_fenced_too(client, admin, asha):
    _, emp = asha
    from app.models import Device
    no_phone = make_employee(client, admin, None, "Chitra", has_phone=False)
    with SessionLocal() as db:
        db.query(Device).filter_by(device_id="asha-phone").one().is_shared = True
        db.commit()
    client.post("/admin/offices", json=OFFICE, headers=admin)
    assert clock(client, emp, "Chitra", for_user_id=no_phone, **FAR).status_code == 403
    assert clock(client, emp, "Chitra", for_user_id=no_phone,
                 **NEAR).json()["accepted"] is True


def test_distance():
    assert round(distance_m(11.0168, 76.9558, 11.0268, 76.9558)) == 1112
    assert distance_m(11.0168, 76.9558, 11.0168, 76.9558) == 0
