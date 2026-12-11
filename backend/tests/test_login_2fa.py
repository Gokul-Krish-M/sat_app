"""Admins need Google Authenticator at every login, and link it at the first one."""

import pytest

from app.core import totp
from app.db import SessionLocal
from app.models import User
from tests.conftest import PASSWORD, login, make_employee
from tests.test_totp import RATES, Clock, code

pytestmark = [pytest.mark.login_2fa, pytest.mark.real_2fa]

ADMIN = {"mobile": "9999999999", "password": "admin123", "device_id": "admin-phone"}


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(totp, "_now", c)
    return c


def post_login(client, **extra):
    return client.post("/auth/login", json={**ADMIN, **extra})


def first_login(client, clock) -> tuple[dict, str]:
    """Walk through the first admin login: setup, then the first code. (headers, secret)"""
    r = client.post("/auth/login/2fa-setup", json=ADMIN)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = post_login(client, totp_code=code(secret, clock))
    assert r.status_code == 200, r.text
    clock.next_code_window()
    return {"Authorization": f"Bearer {r.json()['token']}"}, secret


def test_first_login_links_google_authenticator(client, clock):
    r = post_login(client)
    assert r.status_code == 403 and r.headers["x-2fa"] == "setup_required"
    assert "token" not in r.json()

    r = client.post("/auth/login/2fa-setup", json=ADMIN)
    secret = r.json()["secret"]
    assert r.json()["otpauth_uri"].startswith("otpauth://totp/SAT%20Clock-in")
    # Asking again (app restarted mid-setup) gives the same key: an already scanned QR works
    assert client.post("/auth/login/2fa-setup", json=ADMIN).json()["secret"] == secret

    r = post_login(client, totp_code="000000" if code(secret, clock) != "000000" else "111111")
    assert r.status_code == 403 and r.headers["x-2fa"] == "invalid"
    r = post_login(client, totp_code=code(secret, clock))
    assert r.status_code == 200 and r.json()["user"]["totp_enabled"] is True

    # Linked now: setup at login is refused, a code is needed every time
    clock.next_code_window()
    r = client.post("/auth/login/2fa-setup", json=ADMIN)
    assert r.status_code == 409 and r.headers["x-2fa"] == "code_required"
    r = post_login(client)
    assert r.status_code == 403 and r.headers["x-2fa"] == "code_required"
    assert post_login(client, totp_code=code(secret, clock)).status_code == 200


def test_every_login_needs_a_fresh_code(client, clock):
    _, secret = first_login(client, clock)
    c = code(secret, clock)
    assert post_login(client, totp_code=c).status_code == 200
    r = post_login(client, totp_code=c)  # the same code again
    assert r.status_code == 403 and r.headers["x-2fa"] == "invalid"


def test_wrong_password_never_reaches_the_code(client, clock):
    r = client.post("/auth/login", json={**ADMIN, "password": "wrong-pass"})
    assert r.status_code == 401 and "x-2fa" not in r.headers
    r = client.post("/auth/login/2fa-setup", json={**ADMIN, "password": "wrong-pass"})
    assert r.status_code == 401


def test_wrong_codes_lock_out(client, clock):
    _, secret = first_login(client, clock)
    bad = "000000" if code(secret, clock) != "000000" else "111111"
    for _ in range(5):
        assert post_login(client, totp_code=bad).headers["x-2fa"] == "invalid"
    r = post_login(client, totp_code=code(secret, clock))
    assert r.status_code == 429 and r.headers["x-2fa"] == "locked"


def test_no_second_code_right_after_login(client, clock):
    admin, _ = first_login(client, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    r = client.put(f"/admin/salary/employees/{uid}/config", json=RATES, headers=admin)
    assert r.status_code == 200, r.text  # the login code covers salary changes for a while


def test_employees_log_in_without_a_code(client, clock):
    admin, _ = first_login(client, clock)
    make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    _, data = login(client, "9000000001", PASSWORD, "asha-phone")
    assert data["user"]["role"] == "employee"
    r = client.post("/auth/login/2fa-setup", json={
        "mobile": "9000000001", "password": PASSWORD, "device_id": "asha-phone"})
    assert r.status_code == 403


def test_old_admin_session_without_authenticator_must_log_in_again(client, clock, monkeypatch):
    monkeypatch.setattr(totp, "LOGIN_REQUIRED", False)
    admin, _ = login(client, "9999999999", "admin123", "admin-phone")  # before this change
    monkeypatch.setattr(totp, "LOGIN_REQUIRED", True)
    assert client.get("/admin/employees", headers=admin).status_code == 401
    r = client.get("/auth/me", headers=admin)
    assert r.status_code == 401 and "Google Authenticator" in r.json()["detail"]


def test_reset_2fa_means_linking_again_at_next_login(client, clock):
    first_login(client, clock)
    with SessionLocal() as db:  # what scripts/reset_2fa does
        u = db.query(User).filter_by(mobile="9999999999").one()
        u.totp_secret = u.totp_pending_secret = u.totp_last_step = None
        db.commit()
    assert post_login(client).headers["x-2fa"] == "setup_required"
