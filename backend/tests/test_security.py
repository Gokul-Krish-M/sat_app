"""Attacks and edge cases: spoofing, replay, duplicates, look-alikes, races, API abuse."""

import io
import threading
from datetime import timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.db import SessionLocal
from app.main import app
from app.models import AttendanceEvent, LivenessChallenge
from tests.conftest import (
    PASSWORD,
    clock,
    enroll,
    face,

    get_challenge,
    live_capture,
    login,
    make_employee,
    send_clock,
)


def events(user_id):
    with SessionLocal() as db:
        return db.query(AttendanceEvent).filter_by(user_id=user_id).order_by(AttendanceEvent.id).all()


def age_events(seconds=120):
    with SessionLocal() as db:
        for e in db.query(AttendanceEvent):
            e.ts -= timedelta(seconds=seconds)
        db.commit()


@pytest.fixture
def asha(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    headers, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    return uid, headers


# ======================= liveness is decided by the server =======================


def test_still_photo_with_fake_liveness_label_is_rejected(client, asha, action):
    """The old exploit: POST one still photo with liveness='blink'."""
    uid, emp = asha
    action("blink")
    ch = get_challenge(client, emp).json()
    photo = face("Asha;still")
    # Same still photo sent as every frame: no blink can be measured.
    r = send_clock(client, emp, ch, photo, [photo, photo, photo], liveness="blink")
    assert r.status_code == 200 and r.json()["accepted"] is False
    assert events(uid)[-1].reason == "liveness"


def test_clock_without_challenge_is_refused(client, asha):
    _, emp = asha
    r = client.post("/attendance/clock", files={"image": face("Asha;x")},
                    data={"liveness": "blink"}, headers=emp)
    assert r.status_code == 422  # challenge_id is required


def test_blink_challenge_needs_a_real_blink(client, asha, action):
    uid, emp = asha
    action("blink")
    ch = get_challenge(client, emp).json()
    assert ch["action"] == "blink" and ch["frames_required"] == 3
    # Eyes never close
    r = send_clock(client, emp, ch, face("Asha;b1"),
                   [face("Asha;b2"), face("Asha;b3"), face("Asha;b3b")])
    assert r.json()["accepted"] is False and events(uid)[-1].reason == "liveness"
    assert "Blink not seen" in r.json()["message"]
    # Eyes never open again (photos of an eyes-shut person)
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;b4"),
                   [face("Asha;b5"), face("Asha;closed;b6"), face("Asha;closed;b7")])
    assert r.json()["accepted"] is False and "eyes wide open" in r.json()["message"]


def test_smile_challenge_needs_a_real_smile(client, asha, action):
    uid, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    assert ch["action"] == "smile" and ch["frames_required"] == 2
    r = send_clock(client, emp, ch, face("Asha;s1"), [face("Asha;s2"), face("Asha;s2b")])
    assert r.json()["accepted"] is False and events(uid)[-1].reason == "liveness"
    assert "Smile not seen" in r.json()["message"]
    # Smiling in both frames is not a smile *action* either (a smiling photo)
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;smile;s3"),
                   [face("Asha;smile;s4"), face("Asha;smile;s5")])
    assert r.json()["accepted"] is False


def test_action_must_match_the_challenge(client, asha, action):
    """Doing a smile when the server asked for a blink fails."""
    _, emp = asha
    action("blink")
    ch = get_challenge(client, emp).json()
    final, frames = live_capture("Asha", "smile")
    r = send_clock(client, emp, ch, final, frames)
    assert r.status_code == 422  # wrong number of frames for a blink
    action("blink")
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;q1"),
                   [face("Asha;q2"), face("Asha;smile;q3"), face("Asha;q4")])
    assert r.json()["accepted"] is False


def test_someone_else_blinks_with_employee_photo_attached(client, asha, action):
    """Buddy blinks on camera, then a real (non-live) photo of the employee is attached."""
    uid, emp = asha
    action("blink")
    r = clock(client, emp, "Asha", frames_person="Bala")
    assert r.json()["accepted"] is False and events(uid)[-1].reason == "liveness"


@pytest.mark.parametrize("act", ["blink", "smile"])
def test_honest_live_capture_is_accepted(client, asha, action, act):
    _, emp = asha
    action(act)
    r = clock(client, emp, "Asha")
    assert r.status_code == 200 and r.json()["accepted"] is True, r.text


# ======================= challenge manipulation =======================


def test_challenge_is_single_use(client, asha, action):
    _, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    final, frames = live_capture("Asha", "smile")
    assert send_clock(client, emp, ch, final, frames).json()["accepted"] is True
    age_events()
    final, frames = live_capture("Asha", "smile")
    r = send_clock(client, emp, ch, final, frames)
    assert r.status_code == 409 and "already used" in r.json()["detail"]


def test_expired_challenge_is_refused(client, asha):
    _, emp = asha
    ch = get_challenge(client, emp).json()
    with SessionLocal() as db:
        c = db.get(LivenessChallenge, ch["challenge_id"])
        c.expires_at -= timedelta(minutes=10)
        db.commit()
    final, frames = live_capture("Asha", ch["action"])
    assert send_clock(client, emp, ch, final, frames).status_code == 409


def test_forged_or_foreign_challenge_is_refused(client, admin, asha):
    _, emp = asha
    make_employee(client, admin, "9000000002", "Bala")
    bala, _ = login(client, "9000000002", PASSWORD, "bala-phone")
    ch = get_challenge(client, emp).json()  # issued to Asha
    final, frames = live_capture("Bala", ch["action"])
    assert send_clock(client, bala, ch, final, frames).status_code == 409  # Bala can't use it
    fake = {"challenge_id": "made-up", "action": "blink"}
    final, frames = live_capture("Asha", "blink")
    assert send_clock(client, emp, fake, final, frames).status_code == 409


def test_challenge_bound_to_the_target_person(client, admin, action):
    """Shared phone: a challenge issued for Chitra cannot be used to clock in Devi."""
    make_employee(client, admin, "9000000001", "Asha")
    chitra = make_employee(client, admin, None, "Chitra", has_phone=False)
    devi = make_employee(client, admin, None, "Devi", has_phone=False)
    owner, data = login(client, "9000000001", PASSWORD, "asha-phone")
    client.patch(f"/admin/devices/{data['device']['id']}", json={"is_shared": True}, headers=admin)
    action("smile")
    ch = get_challenge(client, owner, chitra).json()
    final, frames = live_capture("Devi", "smile")
    assert send_clock(client, owner, ch, final, frames, for_user_id=devi).status_code == 409


def test_same_challenge_sent_concurrently_works_once(client, asha, action):
    _, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    payloads = [live_capture("Asha", "smile") for _ in range(5)]
    results = []

    def go(final, frames):
        results.append(send_clock(TestClient(app), emp, ch, final, frames).status_code)

    threads = [threading.Thread(target=go, args=p) for p in payloads]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 409, 409, 409, 409]


def test_challenge_rate_limit(client, asha):
    _, emp = asha
    codes = [get_challenge(client, emp).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_admin_and_staff_with_phone_cannot_be_targeted(client, admin, asha):
    _, emp = asha
    bala = make_employee(client, admin, "9000000002", "Bala")
    assert get_challenge(client, admin).status_code == 403  # admins do not clock in
    assert get_challenge(client, emp, bala).status_code == 403  # not a shared phone
    assert get_challenge(client, emp, 1).status_code == 403


def test_too_many_frames_refused(client, asha):
    _, emp = asha
    ch = get_challenge(client, emp).json()
    frames = [face(f"Asha;z{i}") for i in range(5)]
    assert send_clock(client, emp, ch, face("Asha;z9"), frames).status_code == 422


# ======================= replay / spoofed photos =======================


def test_downloaded_enrollment_photo_is_only_a_thumbnail(client, admin, asha):
    uid, emp = asha
    r = client.get(f"/users/{uid}/photo", headers=emp)
    assert r.status_code == 200
    assert max(Image.open(io.BytesIO(r.content)).size) <= 128
    full = client.get(f"/users/{uid}/photo", headers=admin)
    assert Image.open(io.BytesIO(full.content)).size == (240, 240)


def test_replaying_the_enrollment_photo_is_rejected(client, asha, action):
    uid, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    # Final photo = exact enrollment photo; frame = another copy (resized) of it.
    r = send_clock(client, emp, ch, face("Asha;e1"),
                   [face("Asha;e1;copy"), face("Asha;smile;e1x")])
    assert r.json()["accepted"] is False and events(uid)[-1].reason == "replay"


def test_resized_copy_of_enrollment_photo_is_rejected(client, asha, action):
    uid, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;e2;copy"),
                   [face("Asha;n77"), face("Asha;smile;m77")])
    assert r.json()["accepted"] is False and events(uid)[-1].reason == "replay"


def test_replaying_an_earlier_selfie_is_rejected(client, asha, action):
    uid, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    selfie = face("Asha;smile;day1")
    assert send_clock(client, emp, ch, selfie,
                      [face("Asha;n0"), face("Asha;smile;m0")]).json()["accepted"] is True
    age_events()
    # 1) the exact same file, 2) a resized/re-compressed copy of it
    for i, photo in enumerate([selfie, face("Asha;smile;day1;copy")]):
        ch = get_challenge(client, emp).json()
        r = send_clock(client, emp, ch, photo,
                       [face(f"Asha;n{i + 1}"), face(f"Asha;smile;m{i + 1}")])
        assert r.json()["accepted"] is False and events(uid)[-1].reason == "replay"


# ======================= wrong person / look-alikes =======================


def test_different_person_is_rejected(client, asha):
    uid, emp = asha
    r = clock(client, emp, "Bala")
    assert r.json()["accepted"] is False and events(uid)[-1].reason in ("no_match", "liveness")


def test_close_lookalike_does_not_match(client, asha, action):
    uid, emp = asha
    action("smile")
    r = clock(client, emp, "Asha~0.6")
    assert r.json()["accepted"] is False and events(uid)[-1].reason == "no_match"


def test_ambiguous_face_between_two_employees_is_rejected(client, admin, action):
    """A face that fits Asha and also another employee almost as well is not trusted."""
    make_employee(client, admin, "9000000001", "Asha")
    make_employee(client, admin, "9000000002", "Bala")
    emp, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    action("smile")
    r = clock(client, emp, "Asha+Bala")
    asha_id = client.get("/admin/employees", headers=admin).json()
    assert r.json()["accepted"] is False
    uid = next(u["id"] for u in asha_id if u["name"] == "Asha")
    assert events(uid)[-1].reason in ("ambiguous", "no_match")


def test_action_judged_on_stream_frames_not_on_late_final_photo(client, asha, action):
    """Regression (real phone): the camera takes the final photo ~0.5-1 s after the
    action, when the smile has faded / the eyes are still re-opening. Must be accepted."""
    _, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;late1"),  # neutral final photo
                   [face("Asha;n91"), face("Asha;smile;m91")])
    assert r.json()["accepted"] is True, r.text
    age_events()
    action("blink")
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face("Asha;closed;late2"),  # half-shut final photo
                   [face("Asha;o92"), face("Asha;closed;k92"), face("Asha;a92")])
    assert r.json()["accepted"] is True, r.text


def test_unclear_actions_by_the_real_employee_have_a_higher_limit(client, asha, action):
    """5 unclear blinks (face matched) must not lock the real employee out."""
    _, emp = asha
    action("smile")
    for i in range(5):
        ch = get_challenge(client, emp).json()
        r = send_clock(client, emp, ch, face(f"Asha;u{i}"),
                       [face(f"Asha;un{i}"), face(f"Asha;um{i}")])  # no smile
        assert r.json()["accepted"] is False
    assert clock(client, emp, "Asha").json()["accepted"] is True  # not locked out
    for i in range(10):
        ch = get_challenge(client, emp)
        if ch.status_code == 429:
            break
        send_clock(client, emp, ch.json(), face(f"Asha;w{i}"),
                   [face(f"Asha;wn{i}"), face(f"Asha;wm{i}")])
    assert get_challenge(client, emp).status_code == 429  # 10 unclear attempts: paused


def test_lockout_after_repeated_failures(client, asha):
    uid, emp = asha
    for _ in range(5):
        assert clock(client, emp, "Bala").json()["accepted"] is False
    r = get_challenge(client, emp)
    assert r.status_code == 429 and "Too many failed attempts" in r.json()["detail"]
    # The real employee is also paused (an attacker can't keep guessing either)
    assert clock(client, emp, "Asha").status_code == 429


# ======================= duplicate faces at enrollment =======================


def test_same_person_cannot_be_enrolled_twice(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    ghost = make_employee(client, admin, None, "Ghost", has_phone=False, enroll_face=False)
    # Entirely different photos of the same person (different angle/lighting variants)
    r = client.post(f"/admin/employees/{ghost}/enroll", headers=admin,
                    files=[("photos", face(f"Asha;angle{i}")) for i in range(4)])
    assert r.status_code == 409 and "EMP001 Asha" in r.json()["detail"]
    emps = {u["name"]: u for u in client.get("/admin/employees", headers=admin).json()}
    assert emps["Ghost"]["enrolled"] is False


def test_duplicate_detected_even_with_one_odd_photo(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    ghost = make_employee(client, admin, None, "Ghost", has_phone=False, enroll_face=False)
    # 2 of 3 photos are Asha's face; the third is too different (bad angle): still duplicate
    r = client.post(f"/admin/employees/{ghost}/enroll", headers=admin, files=[
        ("photos", face("Asha;p1")), ("photos", face("Asha;p2")), ("photos", face("Asha~0.5;p3"))])
    assert r.status_code == 409


def test_lookalike_is_blocked_but_clearly_different_person_is_allowed(client, admin):
    make_employee(client, admin, "9000000001", "Asha")
    sib = make_employee(client, admin, None, "Sibling", has_phone=False, enroll_face=False)
    assert enroll(client, admin, sib, "Asha~0.4").status_code == 409
    assert enroll(client, admin, sib, "Bala").status_code == 200


def test_similar_looking_different_person_is_not_a_duplicate(client, admin):
    """A different person at ~0.55 (similar features, same age/ethnicity) is a new face.
    The old 0.6 limit refused them; separate photos of one person stay below ~0.45."""
    make_employee(client, admin, "9000000001", "Asha")
    other = make_employee(client, admin, None, "Other", has_phone=False, enroll_face=False)
    assert enroll(client, admin, other, "Asha~0.5").status_code == 200


def test_inactive_employee_face_cannot_be_reused(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    client.patch(f"/admin/employees/{uid}", json={"active": False}, headers=admin)
    new = make_employee(client, admin, "9000000002", "Asha Again", enroll_face=False)
    r = enroll(client, admin, new, "Asha")
    assert r.status_code == 409 and "(inactive)" in r.json()["detail"]
    # Removing the old employee deletes the face data, which frees the face.
    assert client.delete(f"/admin/employees/{uid}", headers=admin).status_code == 204
    assert enroll(client, admin, new, "Asha").status_code == 200


def test_reenrolling_the_same_employee_is_allowed(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha")
    r = client.post(f"/admin/employees/{uid}/enroll", headers=admin,
                    files=[("photos", face(f"Asha;new{i}")) for i in range(3)])
    assert r.status_code == 200


def test_enrollment_photos_must_be_one_person(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    r = client.post(f"/admin/employees/{uid}/enroll", headers=admin, files=[
        ("photos", face("Asha;1")), ("photos", face("Bala;2")), ("photos", face("Asha;3"))])
    assert r.status_code == 422 and "same person" in r.json()["detail"]


def test_same_photo_three_times_is_refused(client, admin):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    r = client.post(f"/admin/employees/{uid}/enroll", headers=admin,
                    files=[("photos", face("Asha;1"))] * 3)
    assert r.status_code == 422 and "same photo" in r.json()["detail"]


def test_concurrent_duplicate_enrollment_only_one_wins(client, admin, monkeypatch):
    """Two admins enroll the same face for two employees at the same moment."""
    from app.face import engine as face_engine
    from tests.conftest import fake_analyze
    import time

    def slow(data, any_orientation=False):
        time.sleep(0.05)
        return fake_analyze(data, any_orientation)

    monkeypatch.setattr(face_engine, "analyze", slow)
    a = make_employee(client, admin, None, "A", has_phone=False, enroll_face=False)
    b = make_employee(client, admin, None, "B", has_phone=False, enroll_face=False)
    codes = {}

    def go(uid, tag):
        files = [("photos", face(f"Twin;{tag}{i}")) for i in range(3)]
        codes[uid] = TestClient(app).post(f"/admin/employees/{uid}/enroll", headers=admin,
                                          files=files).status_code

    ts = [threading.Thread(target=go, args=(a, "a")), threading.Thread(target=go, args=(b, "b"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes.values()) == [200, 409]


# ======================= poor-quality images =======================


@pytest.mark.parametrize("flag,msg", [("small", "too small"), ("dark", "too dark"),
                                      ("blurry", "blurry"), ("many", "More than one")])
def test_poor_quality_clock_photo(client, asha, action, flag, msg):
    _, emp = asha
    action("smile")
    ch = get_challenge(client, emp).json()
    r = send_clock(client, emp, ch, face(f"Asha;smile;{flag}"),
                   [face("Asha;n1"), face("Asha;smile;m1")])
    assert r.status_code == 422 and msg in r.json()["detail"]


@pytest.mark.parametrize("flag", ["small", "dark", "blurry", "many"])
def test_poor_quality_enrollment_photo(client, admin, flag):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    r = client.post(f"/admin/employees/{uid}/enroll", headers=admin, files=[
        ("photos", face("Asha;1")), ("photos", face(f"Asha;2;{flag}")), ("photos", face("Asha;3"))])
    assert r.status_code == 422 and r.json()["detail"].startswith("Photo 2")


def test_oversized_and_garbage_uploads(client, asha):
    _, emp = asha
    ch = get_challenge(client, emp).json()
    big = ("big.jpg", b"0" * (8 * 1024 * 1024 + 1), "image/jpeg")
    assert send_clock(client, emp, ch, big, []).status_code == 413
    ch = get_challenge(client, emp).json()
    junk = ("x.jpg", b"\x00\x01garbage", "image/jpeg")
    assert send_clock(client, emp, ch, junk, []).status_code == 422


# ======================= simultaneous clock-ins =======================


def test_simultaneous_clock_ins_record_one_event(client, asha, action):
    uid, emp = asha
    action("smile")
    chs = [get_challenge(client, emp).json() for _ in range(6)]
    results = []

    def go(ch):
        final, frames = live_capture("Asha", "smile")
        r = send_clock(TestClient(app), emp, ch, final, frames)
        results.append((r.status_code, r.json().get("accepted")))

    threads = [threading.Thread(target=go, args=(c,)) for c in chs]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count((200, True)) == 1, results
    assert all(code == 429 for code, ok in results if not ok)
    accepted = [e for e in events(uid) if e.status == "accepted"]
    assert len(accepted) == 1 and accepted[0].type == "IN"


# ======================= authentication & tokens =======================


def test_weak_or_missing_jwt_secret_refuses_to_start():
    for bad in ("", "dev-secret-change-me", "replace-with-a-long-random-string", "short"):
        with pytest.raises(ValueError, match="JWT_SECRET"):
            Settings(jwt_secret=bad)
    Settings(jwt_secret="x" * 40)


def test_token_signed_with_the_old_default_secret_is_rejected(client, admin):
    forged = jwt.encode({"sub": "1", "dev": 1, "ver": 0, "exp": 4102444800},
                        "dev-secret-change-me", algorithm="HS256")
    assert client.get("/admin/employees",
                      headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_token_without_version_claim_is_rejected(client, asha):
    from app.core.config import get_settings

    token = jwt.encode({"sub": "2", "dev": 2, "exp": 4102444800},
                       get_settings().jwt_secret, algorithm="HS256")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_password_change_and_deactivation_end_sessions(client, admin, asha):
    uid, emp = asha
    assert client.get("/auth/me", headers=emp).status_code == 200
    client.patch(f"/admin/employees/{uid}", json={"password": "newpass99"}, headers=admin)
    assert client.get("/auth/me", headers=emp).status_code == 401
    emp, _ = login(client, "9000000001", "newpass99", "asha-phone")
    client.patch(f"/admin/employees/{uid}", json={"active": False}, headers=admin)
    assert client.get("/auth/me", headers=emp).status_code == 401


def test_login_brute_force_is_rate_limited(client, admin, asha):
    for i in range(5):
        r = client.post("/auth/login", json={"mobile": "9000000001", "password": f"bad{i}",
                                             "device_id": "asha-phone"})
        assert r.status_code == 401
    # Even the right password is refused while locked
    r = client.post("/auth/login", json={"mobile": "9000000001", "password": PASSWORD,
                                         "device_id": "asha-phone"})
    assert r.status_code == 429


def test_login_rate_limit_per_ip_across_numbers(client, admin):
    codes = [client.post("/auth/login", json={"mobile": f"90000000{i:02d}", "password": "x",
                                              "device_id": "dev-x"}).status_code
             for i in range(21)]
    assert codes[:20] == [401] * 20 and codes[20] == 429


def test_short_passwords_refused(client, admin):
    r = client.post("/admin/employees", headers=admin,
                    json={"name": "X", "mobile": "9000000005", "password": "1234567"})
    assert r.status_code == 422


def test_admin_cannot_lock_everyone_out(client, admin):
    me = client.get("/auth/me", headers=admin).json()["user"]["id"]
    r = client.patch(f"/admin/employees/{me}", json={"active": False}, headers=admin)
    assert r.status_code == 409
    assert client.delete(f"/admin/employees/{me}", headers=admin).status_code == 409
    # With a second admin, one admin may deactivate the other (but never the last one)
    r = client.post("/admin/employees", headers=admin, json={
        "name": "Admin2", "mobile": "9000000009", "password": PASSWORD, "role": "admin"})
    second = r.json()["id"]
    assert client.patch(f"/admin/employees/{second}", json={"active": False},
                        headers=admin).status_code == 200


def test_api_docs_are_hidden(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_csv_formula_injection_is_neutralised(client, admin):
    make_employee(client, admin, None, '=HYPERLINK("http://evil","x")', has_phone=False,
                  enroll_face=False)
    from app.services.attendance import local_today

    d = local_today()
    text = client.get(f"/admin/reports/attendance.csv?year={d.year}&month={d.month}",
                      headers=admin).content.decode("utf-8-sig")
    assert "\n\"'=HYPERLINK" in text  # leading apostrophe: Excel shows text, never runs it


def test_removed_employee_selfie_encodings_are_erased(client, admin, asha, action):
    uid, emp = asha
    action("smile")
    assert clock(client, emp, "Asha").json()["accepted"] is True
    client.delete(f"/admin/employees/{uid}", headers=admin)
    assert all(e.encoding is None and e.selfie_path == "" for e in events(uid))
