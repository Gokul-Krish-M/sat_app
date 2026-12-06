"""Unlink an admin's Google Authenticator, e.g. after losing the phone.

Usage:  python -m scripts.reset_2fa ADMIN01

The admin then links a new authenticator in the app (Attendance tab → menu
(⋮) → Google Authenticator). Until then they can't change salaries or admins. Every
existing login of that admin is ended, so a stolen session can't relink it.
"""

import sys

from sqlalchemy import select

from app.core.security import revoke_tokens
from app.db import SessionLocal
from app.models import User


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    emp_code = sys.argv[1]
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.emp_code == emp_code))
        if not user:
            sys.exit(f"No user with employee number {emp_code}")
        if not user.totp_secret and not user.totp_pending_secret:
            sys.exit(f"{user.name} ({emp_code}) has no Google Authenticator linked.")
        user.totp_secret = None
        user.totp_pending_secret = None
        user.totp_last_step = None
        user.totp_verified_until = None
        user.totp_verified_device = None
        revoke_tokens(user)
        db.commit()
        print(f"Google Authenticator unlinked for {user.name} ({emp_code}). "
              "They must log in again and link a new one in the app.")


if __name__ == "__main__":
    main()
