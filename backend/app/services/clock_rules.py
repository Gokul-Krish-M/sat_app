"""Company clock-in rules: liveness on/off and office geo-fences."""

import math
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ClockSettings, Office

# Used when the settings row is first created (tests turn liveness on to cover it).
DEFAULT_LIVENESS = False
# GPS fixes wander: a phone inside the office can report a point some metres away.
# Up to this much of the phone's reported accuracy is added to the office radius.
MAX_ACCURACY_ALLOWANCE_M = 50
EARTH_RADIUS_M = 6_371_000


def clock_settings(db: Session) -> ClockSettings:
    row = db.get(ClockSettings, 1)
    if row is None:
        row = ClockSettings(id=1, liveness_required=DEFAULT_LIVENESS)
        db.add(row)
        db.flush()
    return row


def liveness_required(db: Session) -> bool:
    row = db.get(ClockSettings, 1)
    return DEFAULT_LIVENESS if row is None else row.liveness_required


def active_offices(db: Session) -> list[Office]:
    return list(db.scalars(select(Office).where(Office.active.is_(True)).order_by(Office.name)))


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance (haversine), in metres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def _fmt_distance(m: float) -> str:
    return f"{m / 1000:.1f} km" if m >= 1000 else f"{round(m)} m"


@dataclass
class Nearest:
    office: Office
    distance: float


def nearest_office(offices: list[Office], lat: float, lng: float) -> Nearest:
    return min((Nearest(o, distance_m(lat, lng, o.lat, o.lng)) for o in offices),
               key=lambda n: n.distance - n.office.radius_m)


def check_location(db: Session, lat: float | None, lng: float | None,
                   accuracy_m: float | None) -> Office | None:
    """Raise unless the phone is inside an active office. No active office: anywhere is
    fine (returns None). Returns the office the phone is in."""
    offices = active_offices(db)
    if not offices:
        return None
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Location is needed to clock in. Turn on location (GPS), allow it for this app, "
            "and try again.",
        )
    allowance = min(max(accuracy_m or 0, 0), MAX_ACCURACY_ALLOWANCE_M)
    n = nearest_office(offices, lat, lng)
    if n.distance <= n.office.radius_m + allowance:
        return n.office
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        f"You are {_fmt_distance(n.distance)} from {n.office.name}. Clock-in works only "
        f"within {_fmt_distance(n.office.radius_m)} of an office.",
    )
