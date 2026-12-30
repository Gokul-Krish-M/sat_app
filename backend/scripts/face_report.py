"""How well separated are the enrolled faces? Read-only; changes nothing.

For every enrolled employee it prints:
* own: distances of their accepted clock-ins to their own enrolled face (how close the
  real person scores; should stay well under FACE_TOLERANCE),
* nearest other: the closest *other* enrolled employee (median over that employee's
  photos; should stay well above FACE_TOLERANCE),
and flags anyone where the two get close, so the thresholds can be checked against real
faces instead of guessed.

Usage:  python -m scripts.face_report
"""

import statistics

from sqlalchemy import select

from app.core.config import get_settings
from app.db import SessionLocal
from app.face import engine
from app.models import AttendanceEvent, EventStatus, User
from app.services.faces import encodings_by_user


def main() -> None:
    s = get_settings()
    with SessionLocal() as db:
        faces = encodings_by_user(db)
        if not faces:
            print("No enrolled faces.")
            return
        print(f"FACE_TOLERANCE {s.face_tolerance}  ambiguity margin {s.face_ambiguity_margin}  "
              f"duplicate {s.duplicate_face_tolerance} / {s.duplicate_face_hard_tolerance}\n")
        warnings = 0
        for uid in sorted(faces):
            user = db.get(User, uid)
            own = [d for d in db.scalars(
                select(AttendanceEvent.distance).where(
                    AttendanceEvent.user_id == uid,
                    AttendanceEvent.status == EventStatus.ACCEPTED,
                    AttendanceEvent.distance.is_not(None),
                )) if d is not None]
            others = [
                (statistics.median(engine.best_distance(known, e) for e in faces[uid]), oid)
                for oid, known in faces.items() if oid != uid
            ]
            line = f"{user.emp_code:<10} {user.name[:24]:<24}"
            line += (f" own {min(own):.3f}-{max(own):.3f} ({len(own)} clock-ins)"
                     if own else " own: no clock-ins yet")
            notes = []
            if own and max(own) > s.face_tolerance - 0.05:
                notes.append("own face scores near the limit: re-enroll in better light")
            if others:
                near, oid = min(others)
                line += f"  nearest other {near:.3f} ({db.get(User, oid).emp_code})"
                if near <= s.face_tolerance + s.face_ambiguity_margin:
                    notes.append("look-alike: clock-ins may be refused as ambiguous")
            print(line + "".join(f"\n    ! {n}" for n in notes))
            warnings += len(notes)
        print(f"\n{warnings} warning(s).")


if __name__ == "__main__":
    main()
