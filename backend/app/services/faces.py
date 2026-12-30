"""Face rules that need the database: duplicate enrollment, look-alikes, replays."""

import logging
import statistics
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.face import engine
from app.models import AttendanceEvent, FaceEncoding, User

log = logging.getLogger(__name__)

# How many of an employee's latest attempts are checked for replayed selfies.
RECENT_EVENTS_FOR_REPLAY = 500


def encodings_by_user(db: Session, exclude_user_id: int | None = None) -> dict[int, list]:
    """Enrolled encodings of every user (active or not), grouped by user id."""
    q = select(FaceEncoding.user_id, FaceEncoding.encoding)
    if exclude_user_id is not None:
        q = q.where(FaceEncoding.user_id != exclude_user_id)
    out: dict[int, list] = {}
    for uid, enc in db.execute(q):
        out.setdefault(uid, []).append(enc)
    return out


def check_enrollment_consistency(encodings: list[list[float]]) -> None:
    """All enrollment photos must show the same person."""
    tol = get_settings().enroll_consistency_tolerance
    for i in range(len(encodings)):
        for j in range(i + 1, len(encodings)):
            if engine.best_distance([encodings[i]], encodings[j]) > tol:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Photos {i + 1} and {j + 1} do not look like the same person",
                )


@dataclass
class Duplicate:
    user: User
    median: float
    closest: float


def find_duplicate(db: Session, user_id: int, encodings: list[list[float]]) -> Duplicate | None:
    """Is this face already enrolled for another employee?

    Each new photo is compared with the other employee's enrolled photos. The median over
    the new photos is used so that a different angle, lighting or expression in one photo
    neither hides a duplicate nor triggers a false one; a single very close photo is
    enough on its own. Inactive employees are included: their face may not be re-used
    under a new employee number while the old record still holds it.
    """
    s = get_settings()
    best: Duplicate | None = None
    nearest: tuple[float, float, int] | None = None  # (median, closest, user id), for the log
    for other_id, known in encodings_by_user(db, exclude_user_id=user_id).items():
        dists = [engine.best_distance(known, e) for e in encodings]
        median, closest = statistics.median(dists), min(dists)
        if nearest is None or median < nearest[0]:
            nearest = (median, closest, other_id)
        if median <= s.duplicate_face_tolerance or closest <= s.duplicate_face_hard_tolerance:
            if best is None or median < best.median:
                best = Duplicate(user=db.get(User, other_id), median=median, closest=closest)
    if nearest:
        # Real distances, for checking the thresholds against actual faces.
        log.info(
            "enroll user %s: nearest other employee id %s median %.3f closest %.3f "
            "(duplicate if median <= %.2f or closest <= %.2f) -> %s",
            user_id, nearest[2], nearest[0], nearest[1], s.duplicate_face_tolerance,
            s.duplicate_face_hard_tolerance, "DUPLICATE" if best else "ok",
        )
    return best


def closest_other_distance(db: Session, user_id: int, encoding: list[float]) -> float:
    """Distance from a face to the nearest *other* enrolled employee."""
    return min(
        (engine.best_distance(k, encoding) for k in encodings_by_user(db, user_id).values()),
        default=float("inf"),
    )


def is_replay(db: Session, user: User, encoding: list[float], sha256: str) -> bool:
    """Same file, or a near-identical face encoding, as an enrollment photo or an earlier
    attempt. Two genuinely separate live photos are never this close (measured ~0.3+);
    a resized/re-compressed copy of one photo is (~0.05)."""
    tol = get_settings().face_replay_distance
    if db.scalar(
        select(AttendanceEvent.id).where(
            AttendanceEvent.user_id == user.id, AttendanceEvent.image_sha256 == sha256
        ).limit(1)
    ):
        return True
    if engine.best_distance([e.encoding for e in user.encodings], encoding) < tol:
        return True
    recent = [
        enc
        for enc in db.scalars(
            select(AttendanceEvent.encoding)
            .where(AttendanceEvent.user_id == user.id, AttendanceEvent.encoding.is_not(None))
            .order_by(AttendanceEvent.id.desc())
            .limit(RECENT_EVENTS_FOR_REPLAY)
        )
        if enc
    ]
    return engine.best_distance(recent, encoding) < tol
