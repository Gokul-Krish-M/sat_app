"""Set a new password for a user, e.g. a forgotten admin password.

Usage:  python -m scripts.set_password ADMIN01
(prompts for the new password)
"""

import getpass
import sys

from sqlalchemy import select

from app.core.security import hash_password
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
        password = getpass.getpass(f"New password for {user.name} (min 6 chars): ")
        if len(password) < 6:
            sys.exit("Password too short")
        if getpass.getpass("Repeat: ") != password:
            sys.exit("Passwords do not match")
        user.password_hash = hash_password(password)
        db.commit()
        login = user.mobile or "(no mobile set — see scripts.set_mobile)"
        print(f"Password updated for {user.name} ({emp_code}). Log in with {login}.")


if __name__ == "__main__":
    main()
