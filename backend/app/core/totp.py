"""Google Authenticator (TOTP, RFC 6238) confirmation for sensitive admin actions.

Each admin links an authenticator app once (Attendance tab → menu (⋮) → Google Authenticator).
After that, salary changes, holiday changes and creating / changing / removing an
admin need a current 6-digit code in the ``X-TOTP-Code`` request header.

* A code works once: the last used time step is stored, so a seen code can't be replayed.
* After a correct code, salary changes from the same phone need no new code for
  TOTP_GRACE_MINUTES (default 15). Admin-account changes always need a fresh code.
* Wrong codes are rate limited per admin (same window and limit as logins by number).
* Errors carry an ``X-2FA`` response header so the app knows what to do:
  ``setup_required`` / ``code_required`` / ``invalid`` / ``locked``.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import quote

from fastapi import Header, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import LoginFailure, Role, User, utcnow

STEP_SECONDS = 30
DIGITS = 6
# Accept the previous and next code too (phone clock drift / typing time).
WINDOW = 1
HEADER = "X-2FA"
# Admins enter a code at every login (and link the authenticator at their first one).
# Tests switch it off except where they cover it.
LOGIN_REQUIRED = True

# Request header holding the code, for endpoints that need confirmation.
TotpCode = Annotated[str | None, Header(alias="X-TOTP-Code", max_length=16)]


def new_secret() -> str:
    """160-bit random secret, base32 (what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def _now() -> float:
    return time.time()


def _utcnow() -> datetime:
    """Naive UTC like the database columns, from the same (test-patchable) clock."""
    return datetime.fromtimestamp(_now(), UTC).replace(tzinfo=None)


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10**DIGITS
    return f"{number:0{DIGITS}d}"


def matching_step(secret: str, code: str | None, after_step: int | None = None) -> int | None:
    """Time step the code belongs to (within the window), or None. Steps at or before
    ``after_step`` (already used) never match."""
    code = (code or "").replace(" ", "").strip()
    if len(code) != DIGITS or not code.isdigit():
        return None
    now = int(_now() // STEP_SECONDS)
    for step in range(now - WINDOW, now + WINDOW + 1):
        if after_step is not None and step <= after_step:
            continue
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, account: str) -> str:
    """The link encoded in the setup QR code."""
    issuer = get_settings().totp_issuer
    label = quote(f"{issuer}:{account}")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}")


# ---------------------------------------------------------------- rate limiting


def _fail_key(user: User) -> str:
    return f"totp:{user.id}"


def check_rate(db: Session, user: User) -> None:
    s = get_settings()
    since = utcnow() - timedelta(minutes=s.login_fail_window_minutes)
    n = db.scalar(select(func.count(LoginFailure.id)).where(
        LoginFailure.key == _fail_key(user), LoginFailure.ts >= since))
    if n >= s.login_fail_limit_mobile:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many wrong codes. Try again in {s.login_fail_window_minutes} minutes.",
            headers={HEADER: "locked"},
        )


def record_failure(db: Session, user: User) -> None:
    db.add(LoginFailure(key=_fail_key(user)))
    db.commit()


def clear_failures(db: Session, user: User) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.key == _fail_key(user)))


# ---------------------------------------------------------------- enforcement


def recently_confirmed(user: User, device_id: int) -> bool:
    return bool(user.totp_secret and user.totp_verified_until
                and user.totp_verified_device == device_id
                and _utcnow() < user.totp_verified_until)


def enforce(db: Session, user: User, code: str | None, grace_device: int | None = None) -> None:
    """Require a valid, unused code from this admin's authenticator. Call it at the
    start of the endpoint, before any change; the caller's commit stores the used step.

    With ``grace_device`` (the phone making the request): a code entered on that phone in
    the last TOTP_GRACE_MINUTES is enough, and a new code starts that window."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    if not user.totp_secret:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Set up Google Authenticator first (Attendance tab → menu (⋮) → Google Authenticator).",
            headers={HEADER: "setup_required"},
        )
    if not code and grace_device is not None and recently_confirmed(user, grace_device):
        return
    if not code:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Enter the 6-digit code from Google Authenticator.",
            headers={HEADER: "code_required"},
        )
    check_rate(db, user)
    step = matching_step(user.totp_secret, code, user.totp_last_step)
    if step is None:
        record_failure(db, user)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Wrong or already used code. Wait for the next code and try again.",
            headers={HEADER: "invalid"},
        )
    user.totp_last_step = step
    grace = get_settings().totp_grace_minutes
    if grace_device is not None and grace > 0:
        user.totp_verified_until = _utcnow() + timedelta(minutes=grace)
        user.totp_verified_device = grace_device
    clear_failures(db, user)


def check_login(db: Session, user: User, code: str | None) -> int | None:
    """Admin login: require a code from the linked authenticator, or, while it is not
    linked yet, the first code of the one being set up (which links it).

    Returns the accepted time step, or None when no code is needed. Raises with the
    X-2FA header: setup_required (link it first: /auth/login/2fa-setup), code_required,
    invalid, locked. The caller commits."""
    if not LOGIN_REQUIRED or user.role != Role.ADMIN:
        return None
    secret = user.totp_secret or user.totp_pending_secret
    if not user.totp_secret and not (code and secret):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Admins need Google Authenticator. Link it now to finish logging in.",
            headers={HEADER: "setup_required"},
        )
    if not code:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Enter the 6-digit code from Google Authenticator.",
            headers={HEADER: "code_required"},
        )
    check_rate(db, user)
    step = matching_step(secret, code, user.totp_last_step if user.totp_secret else None)
    if step is None:
        record_failure(db, user)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Wrong or already used code. Check the phone's time is automatic, wait for "
            "the next code and try again.",
            headers={HEADER: "invalid"},
        )
    if not user.totp_secret:  # first code of a new authenticator: link it
        user.totp_secret = secret
        user.totp_pending_secret = None
    user.totp_last_step = step
    clear_failures(db, user)
    return step


def start_grace(user: User, device_id: int) -> None:
    """A code was just entered on this phone: salary changes from it need no new code
    for TOTP_GRACE_MINUTES (so logging in isn't followed by a second code at once)."""
    grace = get_settings().totp_grace_minutes
    if grace > 0:
        user.totp_verified_until = _utcnow() + timedelta(minutes=grace)
        user.totp_verified_device = device_id
