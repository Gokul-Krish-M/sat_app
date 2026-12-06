"""Google Authenticator confirmation for salary and admin changes (core/totp.py)."""

import base64

import pytest

from app.core import totp
from tests.conftest import PASSWORD, login, make_employee

pytestmark = pytest.mark.real_2fa

RATES = {"daily_wage": "500", "transport": "0", "ot_rate": "62.5"}


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t

    def next_code_window(self):
        self.t += totp.STEP_SECONDS


@pytest.fixture
def no_grace(monkeypatch):
    """Every change asks for a code (tests of the per-request checks)."""
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "totp_grace_minutes", 0)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(totp, "_now", c)
    return c


def code(secret, clock, offset=0):
    return totp.code_at(secret, int(clock.t // totp.STEP_SECONDS) + offset)


def link(client, admin, clock, password="admin123"):
    """Link an authenticator for the logged-in admin; returns the secret."""
    r = client.post("/auth/2fa/setup", json={"password": password}, headers=admin)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = client.post("/auth/2fa/confirm", json={"code": code(secret, clock)}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["totp_enabled"] is True
    clock.next_code_window()  # tests start from a fresh code
    return secret


def put_rates(client, admin, uid, c=None):
    headers = {**admin, **({"X-TOTP-Code": c} if c else {})}
    return client.put(f"/admin/salary/employees/{uid}/config", json=RATES, headers=headers)


# ---------------------------------------------------------------- the algorithm


def test_rfc6238_test_vector():
    # RFC 6238 appendix B, SHA1, T=59s -> 94287082 (8 digits); last 6 digits: 287082
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code_at(secret, 59 // 30) == "287082"


def test_window_and_format(clock):
    s = totp.new_secret()
    assert totp.matching_step(s, code(s, clock)) is not None
    assert totp.matching_step(s, code(s, clock, -1)) is not None  # previous code: ok
    assert totp.matching_step(s, code(s, clock, -2)) is None  # too old
    assert totp.matching_step(s, "12 34 5") is None
    assert totp.matching_step(s, "abcdef") is None
    assert totp.matching_step(s, None) is None


def test_otpauth_uri_for_qr():
    uri = totp.otpauth_uri("ABC", "Krish (9876543210)")
    assert uri.startswith("otpauth://totp/Face%20Attendance%3AKrish")
    assert "secret=ABC" in uri and "issuer=Face%20Attendance" in uri


# ---------------------------------------------------------------- setup


def test_setup_needs_password_and_a_first_code(client, admin, clock):
    r = client.post("/auth/2fa/setup", json={"password": "wrong-password"}, headers=admin)
    assert r.status_code == 403
    r = client.post("/auth/2fa/setup", json={"password": "admin123"}, headers=admin)
    secret = r.json()["secret"]
    assert r.json()["otpauth_uri"].startswith("otpauth://totp/")
    # Not active until confirmed
    assert client.get("/auth/me", headers=admin).json()["user"]["totp_enabled"] is False
    r = client.post("/auth/2fa/confirm", json={"code": "000000"}, headers=admin)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "invalid"
    r = client.post("/auth/2fa/confirm", json={"code": code(secret, clock)}, headers=admin)
    assert r.status_code == 200
    assert client.get("/auth/me", headers=admin).json()["user"]["totp_enabled"] is True


def test_the_linking_code_confirms_one_change_then_is_used(client, admin, clock):
    # Linking in the middle of a change: the app retries the change with the same code
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    secret = client.post("/auth/2fa/setup", json={"password": "admin123"},
                         headers=admin).json()["secret"]
    c = code(secret, clock)
    assert client.post("/auth/2fa/confirm", json={"code": c}, headers=admin).status_code == 200
    assert put_rates(client, admin, uid, c).status_code == 200
    r = put_rates(client, admin, uid, c)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "invalid"
    # An older code from the window never works
    assert put_rates(client, admin, uid, code(secret, clock, -1)).status_code == 403


def test_confirm_without_setup(client, admin, clock):
    assert client.post("/auth/2fa/confirm", json={"code": "123456"},
                       headers=admin).status_code == 409


def test_replacing_the_authenticator_needs_the_old_code(client, admin, clock):
    old = link(client, admin, clock)
    r = client.post("/auth/2fa/setup", json={"password": "admin123"}, headers=admin)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required"
    r = client.post("/auth/2fa/setup", json={"password": "admin123", "code": code(old, clock)},
                    headers=admin)
    assert r.status_code == 200
    new = r.json()["secret"]
    assert new != old
    # The old authenticator keeps working until the new one is confirmed
    clock.next_code_window()
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    assert put_rates(client, admin, uid, code(old, clock)).status_code == 200


def test_employees_cannot_set_up_2fa(client, admin, clock):
    make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    emp, _ = login(client, "9000000001", PASSWORD, "asha-phone")
    assert client.post("/auth/2fa/setup", json={"password": PASSWORD},
                       headers=emp).status_code == 403


# ---------------------------------------------------------------- enforcement


def test_salary_change_needs_a_linked_authenticator_and_a_code(client, admin, clock):
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    r = put_rates(client, admin, uid)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "setup_required"

    secret = link(client, admin, clock)
    r = put_rates(client, admin, uid)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required"
    r = put_rates(client, admin, uid, "000000")
    assert r.status_code == 403 and r.headers[totp.HEADER] == "invalid"
    # Nothing was saved by the refused requests
    assert client.get("/admin/salary/employees", headers=admin).json() == []

    assert put_rates(client, admin, uid, code(secret, clock)).status_code == 200
    emps = client.get("/admin/salary/employees", headers=admin).json()
    assert [e["user_id"] for e in emps] == [uid]


def test_a_code_works_only_once(client, admin, clock, no_grace):
    secret = link(client, admin, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    c = code(secret, clock)
    assert put_rates(client, admin, uid, c).status_code == 200
    r = put_rates(client, admin, uid, c)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "invalid"
    # Nor an older one from the window
    assert put_rates(client, admin, uid, code(secret, clock, -1)).status_code == 403
    clock.next_code_window()
    assert put_rates(client, admin, uid, code(secret, clock)).status_code == 200


def test_wrong_codes_lock_out(client, admin, clock, no_grace):
    secret = link(client, admin, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    for _ in range(5):
        assert put_rates(client, admin, uid, "000000").status_code == 403
    r = put_rates(client, admin, uid, code(secret, clock))
    assert r.status_code == 429 and r.headers[totp.HEADER] == "locked"


def test_every_salary_change_is_guarded(client, admin, clock, no_grace):
    secret = link(client, admin, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    assert put_rates(client, admin, uid, code(secret, clock)).status_code == 200
    clock.next_code_window()

    import datetime as dt
    y, m = dt.date.today().year, dt.date.today().month
    body = {"overrides": {}}
    calls = [
        ("put", f"/admin/salary/{uid}/{y}/{m}", body),
        ("post", f"/admin/salary/{uid}/{y}/{m}/finalize", body),
        ("post", "/admin/salary/holidays", {"day": f"{y}-12-25", "name": "Christmas"}),
    ]
    for method, url, b in calls:
        r = getattr(client, method)(url, json=b, headers=admin)
        assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required", url
        r = getattr(client, method)(url, json=b, headers={**admin, "X-TOTP-Code": code(secret, clock)})
        assert r.status_code in (200, 201), (url, r.text)
        clock.next_code_window()

    hid = client.get(f"/admin/salary/holidays?year={y}", headers=admin).json()[0]["id"]
    assert client.delete(f"/admin/salary/holidays/{hid}", headers=admin).status_code == 403
    r = client.delete(f"/admin/salary/holidays/{hid}",
                      headers={**admin, "X-TOTP-Code": code(secret, clock)})
    assert r.status_code == 204
    # Previewing a calculation changes nothing: no code needed
    assert client.get(f"/admin/salary/{uid}/{y}/{m}", headers=admin).status_code == 200


def test_admin_accounts_are_guarded_employees_are_not(client, admin, clock):
    secret = link(client, admin, clock)
    # Plain employees: no code
    make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    new_admin = {"name": "Second Admin", "mobile": "9000000009", "password": "admin-pass",
                 "role": "admin"}
    r = client.post("/admin/employees", json=new_admin, headers=admin)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required"
    r = client.post("/admin/employees", json=new_admin,
                    headers={**admin, "X-TOTP-Code": code(secret, clock)})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    clock.next_code_window()

    # Changing another admin's password would take over that account
    r = client.patch(f"/admin/employees/{aid}", json={"password": "taken-over"}, headers=admin)
    assert r.status_code == 403
    r = client.patch(f"/admin/employees/{aid}", json={"password": "new-pass-1"},
                     headers={**admin, "X-TOTP-Code": code(secret, clock)})
    assert r.status_code == 200
    clock.next_code_window()

    assert client.delete(f"/admin/employees/{aid}", headers=admin).status_code == 403
    assert client.delete(f"/admin/employees/{aid}",
                         headers={**admin, "X-TOTP-Code": code(secret, clock)}).status_code == 204


# ---------------------------------------------------------------- remembered code


def test_one_code_covers_salary_changes_for_a_while_on_that_phone(client, admin, clock):
    secret = link(client, admin, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    assert put_rates(client, admin, uid).headers[totp.HEADER] == "code_required"
    assert put_rates(client, admin, uid, code(secret, clock)).status_code == 200
    # Next changes within 15 minutes: no code
    clock.t += 14 * 60
    assert put_rates(client, admin, uid).status_code == 200
    import datetime as dt
    y = dt.date.today().year
    r = client.post("/admin/salary/holidays", json={"day": f"{y}-12-25", "name": "Christmas"},
                    headers=admin)
    assert r.status_code == 201
    # After that, ask again
    clock.t += 2 * 60
    assert put_rates(client, admin, uid).headers[totp.HEADER] == "code_required"


def test_remembered_code_is_for_that_phone_only(client, admin, clock):
    secret = link(client, admin, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    assert put_rates(client, admin, uid, code(secret, clock)).status_code == 200
    other_phone, _ = login(client, "9999999999", "admin123", "admin-tablet")
    r = put_rates(client, other_phone, uid)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required"


def test_admin_account_changes_always_need_a_fresh_code(client, admin, clock):
    secret = link(client, admin, clock)
    uid = make_employee(client, admin, "9000000001", "Asha", enroll_face=False)
    assert put_rates(client, admin, uid, code(secret, clock)).status_code == 200
    new_admin = {"name": "Second Admin", "mobile": "9000000009", "password": "admin-pass",
                 "role": "admin"}
    r = client.post("/admin/employees", json=new_admin, headers=admin)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required"
    r = client.post("/auth/2fa/setup", json={"password": "admin123"}, headers=admin)
    assert r.status_code == 403 and r.headers[totp.HEADER] == "code_required"
