"""List employees whose enrolled faces look like the same person.

Enrollment now refuses duplicates, but data enrolled before that check may still hold
some (e.g. one person under two employee numbers). Read-only; changes nothing.

Usage:  python -m scripts.find_duplicate_faces
"""

import itertools
import statistics

from app.core.config import get_settings
from app.db import SessionLocal
from app.face import engine
from app.models import User
from app.services.faces import encodings_by_user


def main() -> None:
    s = get_settings()
    with SessionLocal() as db:
        faces = encodings_by_user(db)
        found = 0
        for a, b in itertools.combinations(sorted(faces), 2):
            dists = [engine.best_distance(faces[a], e) for e in faces[b]]
            median = statistics.median(dists)
            if median <= s.duplicate_face_tolerance or min(dists) <= s.duplicate_face_hard_tolerance:
                ua, ub = db.get(User, a), db.get(User, b)
                print(f"{ua.emp_code} {ua.name}  <->  {ub.emp_code} {ub.name}   "
                      f"median distance {median:.3f}")
                found += 1
        print(f"{found} possible duplicate pair(s) among {len(faces)} enrolled people.")


if __name__ == "__main__":
    main()
