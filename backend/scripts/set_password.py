"""Set a new password for a user, e.g. a forgotten admin password.

Usage:  python -m scripts.set_password ADMIN01
(prompts for the new password; or set NEW_PASSWORD in the environment, e.g. on
Windows where piping into the prompt does not work)
Every existing login of that user is ended.
"""

import getpass
import os
import sys

from sqlalchemy import select

from app.core.security import hash_password, revoke_tokens
from app.db import SessionLocal
from app.models import User
from app.schemas import MIN_PASSWORD_LEN


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    emp_code = sys.argv[1]
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.emp_code == emp_code))
        if not user:
            sys.exit(f"No user with employee number {emp_code}")
        password = os.environ.get("NEW_PASSWORD")
        if password is None:
            password = getpass.getpass(
                f"New password for {user.name} (min {MIN_PASSWORD_LEN} chars): "
            )
            if getpass.getpass("Repeat: ") != password:
                sys.exit("Passwords do not match")
        if len(password) < MIN_PASSWORD_LEN:
            sys.exit("Password too short")
        user.password_hash = hash_password(password)
        revoke_tokens(user)
        db.commit()
        login = user.mobile or "(no mobile set — see scripts.set_mobile)"
        print(f"Password updated for {user.name} ({emp_code}). Log in with {login}.")


if __name__ == "__main__":
    main()
