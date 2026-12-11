import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="attendance-test-"))
# Must be set before the app (and its DB engine) is imported.
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp / 'test.db'}"
os.environ["MEDIA_DIR"] = str(_tmp / "media")
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-bytes-long"
os.environ.pop("ENABLE_DOCS", None)

import hashlib  # noqa: E402
import io  # noqa: E402
import itertools  # noqa: E402
import re  # noqa: E402

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app.core import totp  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.face import engine as face_engine  # noqa: E402
from app.face import liveness  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Role, User  # noqa: E402

PASSWORD = "secret12"

# ---------------------------------------------------------------------------
# Fake face engine. API tests describe each photo with a token instead of a real face:
#
#   "Asha;e1"            Asha, photo variant "e1" (variants differ by ~0.2, like real
#                        separate photos of one person; same-person limit is 0.5)
#   "Asha~0.45;x"        a different person who looks like Asha (distance ~0.45 + noise)
#   "Asha+Bala;x"        a face half-way between Asha and Bala (ambiguous)
#   flags:  closed (eyes closed)  smile  small  dark  blurry  many (two faces)
#           copy (a resized copy of the same photo: nearly identical encoding)
#
# The token is stored as a JPEG comment in a real 240x240 JPEG, so the rest of the
# app (thumbnails, selfie downscaling) works on real image bytes.
# ---------------------------------------------------------------------------

_MARK = re.compile(rb"FAKEFACE\[(.*?)\]")


def _unit(seed: str) -> np.ndarray:
    rng = np.random.default_rng(int(hashlib.sha256(seed.encode()).hexdigest(), 16) % 2**32)
    v = rng.normal(size=128)
    return v / np.linalg.norm(v)


def _identity(name: str) -> np.ndarray:
    if "+" in name:
        a, b = name.split("+", 1)
        return (_identity(a) + _identity(b)) / 2
    if "~" in name:
        base, d = name.split("~", 1)
        return _identity(base) + float(d) * _unit("lookalike:" + name)
    return _unit("person:" + name)


def _encoding(token: str) -> np.ndarray:
    parts = token.split(";")
    if "copy" in parts:
        original = ";".join(p for p in parts if p != "copy")
        return _encoding(original) + 0.02 * _unit("copy:" + token)
    # Same person, different photo: ~0.2 apart (real separate photos: 0.2-0.45).
    return _identity(parts[0]) + 0.15 * _unit("photo:" + token)


def fake_analyze(data: bytes, any_orientation: bool = False) -> face_engine.FaceAnalysis:
    m = _MARK.search(data)
    if not m:
        raise face_engine.FaceError("No face found")
    token = m.group(1).decode()
    flags = set(token.split(";")[1:])
    if "many" in flags:
        raise face_engine.FaceError("More than one face found")
    return face_engine.FaceAnalysis(
        encoding=_encoding(token).tolist(),
        face_px=40 if "small" in flags else 200,
        brightness=10.0 if "dark" in flags else 120.0,
        sharpness=2.0 if "blurry" in flags else 100.0,
        ear=0.08 if "closed" in flags else 0.30,
        mouth_ratio=1.15 if "smile" in flags else 0.92,
    )


def face_bytes(token: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (240, 240), (180, 150, 130)).save(
        buf, "JPEG", comment=b"FAKEFACE[" + token.encode() + b"]"
    )
    return buf.getvalue()


def face(token: str) -> tuple[str, bytes, str]:
    return ("f.jpg", face_bytes(token), "image/jpeg")


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "real_2fa: run with the real Google Authenticator check (see test_totp.py)")
    config.addinivalue_line(
        "markers", "login_2fa: admins need a Google Authenticator code to log in "
                   "(see test_login_2fa.py)")


@pytest.fixture(autouse=True)
def _skip_2fa(request, monkeypatch):
    """Most API tests are about salary/admin logic, not 2FA: accept every request
    there. Tests marked ``real_2fa`` (test_totp.py) exercise the real check."""
    if "real_2fa" not in request.keywords:
        monkeypatch.setattr(totp, "enforce", lambda *a, **k: None)
    # Logging in as admin needs a code too; only test_login_2fa.py covers it.
    monkeypatch.setattr(totp, "LOGIN_REQUIRED", "login_2fa" in request.keywords)


@pytest.fixture(autouse=True)
def _db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        db.add(User(emp_code="ADMIN01", name="Admin", mobile="9999999999", role=Role.ADMIN,
                    password_hash=hash_password("admin123")))
        db.commit()
    yield


@pytest.fixture
def client(monkeypatch):
    # API tests use a fake engine; tests/test_engine.py exercises real dlib.
    monkeypatch.setattr(face_engine, "analyze", fake_analyze)
    return TestClient(app)


@pytest.fixture(autouse=True)
def liveness_on(monkeypatch):
    """Most tests were written for blink/smile: keep liveness on unless a test turns it
    off through the admin API (the real default is off)."""
    from app.services import clock_rules
    monkeypatch.setattr(clock_rules, "DEFAULT_LIVENESS", True)


@pytest.fixture
def action(monkeypatch):
    """Force the server's liveness action: action("blink") / action("smile")."""
    def force(name: str):
        monkeypatch.setattr(liveness, "pick_action", lambda: liveness.Action(name))
    return force


def login(client, mobile, password, device_id):
    r = client.post("/auth/login", json={"mobile": mobile, "password": password,
                                         "device_id": device_id})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()


@pytest.fixture
def admin(client):
    return login(client, "9999999999", "admin123", "admin-phone")[0]


def enroll(client, admin, uid, name, n=3):
    return client.post(f"/admin/employees/{uid}/enroll", headers=admin,
                       files=[("photos", face(f"{name};e{i}")) for i in range(1, n + 1)])


def make_employee(client, admin, mobile, name, has_phone=True, enroll_face=True, face_of=None):
    """Create via the API (employee number is auto-assigned) and optionally enroll."""
    body = {"name": name, "has_phone": has_phone}
    if mobile:
        body["mobile"] = mobile
    if has_phone:
        body["password"] = PASSWORD
    r = client.post("/admin/employees", json=body, headers=admin)
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    if enroll_face:
        r = enroll(client, admin, uid, face_of or name)
        assert r.status_code == 200, r.text
        assert r.json()["enrolled"] is True
    return uid


_n = itertools.count()


def get_challenge(client, headers, for_user_id=None):
    body = {"for_user_id": for_user_id} if for_user_id else {}
    return client.post("/attendance/challenge", json=body, headers=headers)


def live_capture(person: str, action: str, frames_person: str | None = None):
    """What the phone sends for a real live capture: (final photo, frames)."""
    i = next(_n)
    fp = frames_person or person
    if action == "none":  # liveness off: just the photo
        return face(f"{person};c{i}"), []
    if action == "blink":  # stream frames: open, closed, open again
        return face(f"{person};c{i}"), [face(f"{fp};o{i}"), face(f"{fp};closed;k{i}"),
                                        face(f"{fp};a{i}")]
    # stream frames: neutral, smiling (final photo may already be neutral again)
    return face(f"{person};c{i}"), [face(f"{fp};n{i}"), face(f"{fp};smile;m{i}")]


def send_clock(client, headers, challenge, final, frames, for_user_id=None, **form):
    data = {"challenge_id": challenge["challenge_id"], **form}
    if for_user_id:
        data["for_user_id"] = str(for_user_id)
    files = [("image", final)] + [("frames", f) for f in frames]
    return client.post("/attendance/clock", files=files, data=data, headers=headers)


def clock(client, headers, person, for_user_id=None, frames_person=None, **form):
    """Full, honest clock attempt: challenge -> live capture of `person` -> clock."""
    r = get_challenge(client, headers, for_user_id)
    if r.status_code != 200:
        return r
    ch = r.json()
    final, frames = live_capture(person, ch["action"], frames_person)
    return send_clock(client, headers, ch, final, frames, for_user_id, **form)
