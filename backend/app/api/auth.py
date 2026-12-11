from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import device_out, user_out
from app.core.config import get_settings
from app.core.security import (
    Session_,
    can_log_in,
    create_token,
    current_session,
    owns_device,
    require_admin,
    verify_password,
)
from app.core import totp
from app.db import get_db
from app.models import Device, LoginFailure, Role, User, utcnow
from app.schemas import LoginIn, LoginOut, TotpCodeIn, TotpSetupIn, TotpSetupOut, UserOut
from app.services import media
from app.services.employees import normalize_mobile

router = APIRouter(tags=["auth"])

# Same message for unknown number and wrong password: don't reveal which numbers exist.
_BAD_LOGIN = "Wrong mobile number or password"


def _password_login(body: LoginIn, request: Request, db: Session) -> User:
    """Rate-limited mobile + password check shared by login and first-login 2FA setup."""
    try:
        mobile = normalize_mobile(body.mobile)
    except HTTPException:
        mobile = None
    keys = [f"ip:{request.client.host if request.client else 'unknown'}"]
    if mobile:
        keys.append(f"m:{mobile}")
    _check_login_rate(db, keys)

    user = db.scalar(select(User).where(User.mobile == mobile)) if mobile else None
    if not user or not user.active or not verify_password(body.password, user.password_hash):
        for k in keys:
            db.add(LoginFailure(key=k))
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, _BAD_LOGIN)
    db.execute(delete(LoginFailure).where(LoginFailure.key == f"m:{mobile}"))
    db.commit()
    if not can_log_in(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Login is blocked for this account (no own phone). Use a shared phone or ask the admin.",
        )
    return user


@router.post("/auth/login", response_model=LoginOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> LoginOut:
    """Anyone may log in on any phone. The first phone an employee logs in on becomes
    their registered phone, the only one they can clock in on (until the admin resets
    it). On other phones they can view their attendance. Admins also need a Google
    Authenticator code every time (and link it at their first login)."""
    user = _password_login(body, request, db)
    step = totp.check_login(db, user, body.totp_code)

    device = db.scalar(select(Device).where(Device.device_id == body.device_id))
    # Employees get exactly one phone; admins may use several (e.g. phone + tablet).
    may_register = user.role == Role.ADMIN or not user.devices
    if device is None:
        device = Device(device_id=body.device_id, model=body.device_model,
                        owner_user_id=user.id if may_register else None)
        db.add(device)
    elif device.owner_user_id is None and may_register:
        device.owner_user_id = user.id
        device.registered_at = utcnow()
    db.flush()
    if step is not None:
        totp.start_grace(user, device.id)
    db.commit()
    db.refresh(device)
    return _login_out(user, device, create_token(user, device.id))


def _login_out(user: User, device: Device, token: str) -> LoginOut:
    can_clock = device.owner_user_id == user.id
    note = ""
    if not can_clock and user.role != Role.ADMIN:
        note = ("This phone is registered to another employee. You can see your attendance "
                "here, but clock in and out on your own phone."
                if device.owner_user_id is not None else
                "This is not your registered phone. You can see your attendance here, but "
                "clock in and out on your own phone. Changed phones? Ask the admin to reset "
                "your old one.")
    return LoginOut(token=token, user=user_out(user), device=device_out(device),
                    can_clock=can_clock, clock_note=note)


@router.post("/auth/login/2fa-setup", response_model=TotpSetupOut)
def login_totp_setup(body: LoginIn, request: Request,
                     db: Session = Depends(get_db)) -> TotpSetupOut:
    """First login of an admin without Google Authenticator: the secret to link (shown
    as a QR code / link). Logging in with its first code links it (see totp.check_login).
    Once linked, this is refused: moving it to a new phone needs the old one's code
    (menu → Google Authenticator, or the reset_2fa script)."""
    user = _password_login(body, request, db)
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins use Google Authenticator")
    if user.totp_secret:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Google Authenticator is already linked. Enter its code to log in.",
                            headers={totp.HEADER: "code_required"})
    if not user.totp_pending_secret:
        user.totp_pending_secret = totp.new_secret()
        db.commit()
    secret = user.totp_pending_secret
    account = f"{user.name} ({user.mobile})" if user.mobile else user.name
    return TotpSetupOut(secret=secret, otpauth_uri=totp.otpauth_uri(secret, account))


def _check_login_rate(db: Session, keys: list[str]) -> None:
    """Brute-force guard: too many failures for one number or from one address."""
    s = get_settings()
    since = utcnow() - timedelta(minutes=s.login_fail_window_minutes)
    db.execute(delete(LoginFailure).where(LoginFailure.ts < since))  # keep the table small
    for key in keys:
        limit = s.login_fail_limit_ip if key.startswith("ip:") else s.login_fail_limit_mobile
        n = db.scalar(
            select(func.count(LoginFailure.id)).where(LoginFailure.key == key, LoginFailure.ts >= since)
        )
        if n >= limit:
            db.commit()
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Too many failed logins. Try again in {s.login_fail_window_minutes} minutes.",
            )
    db.commit()


@router.get("/auth/me", response_model=LoginOut)
def me(sess: Session_ = Depends(current_session)) -> LoginOut:
    if sess.user.role == Role.ADMIN:
        require_admin(sess)  # an admin without Google Authenticator must log in again
    return _login_out(sess.user, sess.device, "")


# ---------------------------------------------------------------- Google Authenticator


@router.post("/auth/2fa/setup", response_model=TotpSetupOut)
def totp_setup(
    body: TotpSetupIn, sess: Session_ = Depends(require_admin), db: Session = Depends(get_db)
) -> TotpSetupOut:
    """Start linking an authenticator app: returns a new secret (shown as a QR code).
    It becomes active only after /auth/2fa/confirm with a first code. Replacing an
    already linked authenticator also needs a code from the old one."""
    user = sess.user
    totp.check_rate(db, user)
    if not verify_password(body.password, user.password_hash):
        totp.record_failure(db, user)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Wrong password")
    if user.totp_secret:
        totp.enforce(db, user, body.code)
    secret = totp.new_secret()
    user.totp_pending_secret = secret
    db.commit()
    account = f"{user.name} ({user.mobile})" if user.mobile else user.name
    return TotpSetupOut(secret=secret, otpauth_uri=totp.otpauth_uri(secret, account))


@router.post("/auth/2fa/confirm", response_model=UserOut)
def totp_confirm(
    body: TotpCodeIn, sess: Session_ = Depends(require_admin), db: Session = Depends(get_db)
) -> UserOut:
    """Finish linking: the first code from the app proves it was set up correctly."""
    user = sess.user
    if not user.totp_pending_secret:
        raise HTTPException(status.HTTP_409_CONFLICT, "Start the Google Authenticator setup first")
    totp.check_rate(db, user)
    step = totp.matching_step(user.totp_pending_secret, body.code)
    if step is None:
        totp.record_failure(db, user)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Wrong code. Check the phone's time is automatic, and enter the current code.",
            headers={totp.HEADER: "invalid"},
        )
    user.totp_secret = user.totp_pending_secret
    user.totp_pending_secret = None
    # The linking code may confirm one change right away (the app retries the change
    # the admin was making with it), so they needn't wait for the next code. Then it's used.
    user.totp_last_step = step - 1
    totp.clear_failures(db, user)
    db.commit()
    return user_out(user)


@router.get("/users/{user_id}/photo", response_class=FileResponse)
def user_photo(
    user_id: int, sess: Session_ = Depends(current_session), db: Session = Depends(get_db)
):
    """Enrollment photo. Admins get the full photo. The user themselves, and shared phones
    (for no-phone staff), get only a small thumbnail: enough to recognise the person in a
    list, useless as a photo to replay for clock-in."""
    target = db.get(User, user_id)
    if not target or not target.encodings:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No photo")
    is_admin = sess.user.role == Role.ADMIN
    allowed = (
        is_admin
        or sess.user.id == target.id
        or (sess.device.is_shared and owns_device(sess) and not target.has_phone)
    )
    if not allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed")
    rel = target.encodings[0].photo_path
    if is_admin:
        path = media.resolve(rel)
        if not path:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No photo")
        return FileResponse(path, media_type="image/jpeg")
    thumb = media.thumbnail(rel)
    if not thumb:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No photo")
    return Response(thumb, media_type="image/jpeg", headers={"Cache-Control": "private"})
