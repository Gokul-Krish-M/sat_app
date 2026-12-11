from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import get_db
from app.models import Device, Role, User

_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_token(user: User, device_pk: int) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "dev": device_pk,
        # Bumped on password change / deactivation, which revokes every older token.
        "ver": user.token_version,
        "iat": now,
        "exp": now + timedelta(hours=s.jwt_expire_hours),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


@dataclass
class Session_:
    user: User
    device: Device


def current_session(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Session_:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    if creds is None:
        raise unauthorized
    try:
        payload = jwt.decode(
            creds.credentials,
            get_settings().jwt_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "dev", "ver"]},
        )
        user_id, device_pk, version = int(payload["sub"]), int(payload["dev"]), int(payload["ver"])
    except (jwt.PyJWTError, TypeError, ValueError):
        raise unauthorized
    user = db.get(User, user_id)
    device = db.get(Device, device_pk)
    # Device reset by admin -> token is no longer valid. (A phone registered to someone
    # else is fine: anyone may log in on any phone; clock-in checks owns_device().)
    if not user or not can_log_in(user) or not device:
        raise unauthorized
    # Password changed or account deactivated since this token was issued.
    if version != user.token_version:
        raise unauthorized
    return Session_(user=user, device=device)


def revoke_tokens(user: User) -> None:
    """Invalidate every token issued to this user so far (they must log in again)."""
    user.token_version = (user.token_version or 0) + 1


def can_log_in(user: User) -> bool:
    """Staff marked 'no phone' are blocked from logging in; they use a shared phone."""
    return user.active and (user.has_phone or user.role == Role.ADMIN)


def owns_device(sess: Session_) -> bool:
    """The phone in use is registered to the logged-in user (clock-in works on it)."""
    return sess.device.owner_user_id == sess.user.id


def require_admin(sess: Session_ = Depends(current_session)) -> Session_:
    from app.core import totp

    if sess.user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin only")
    if totp.LOGIN_REQUIRED and not sess.user.totp_secret:
        # Logged in before Google Authenticator became required at login: log in again,
        # which walks through linking it.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "Log in again to set up Google Authenticator.")
    return sess
