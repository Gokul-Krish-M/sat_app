"""Day boundaries in the company timezone and the per-employee daily summary."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AttendanceEvent, EventStatus, EventType, Role, User


def to_local(ts: datetime) -> datetime:
    return ts.replace(tzinfo=UTC).astimezone(get_settings().tz)


def day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    tz = get_settings().tz
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC).replace(tzinfo=None)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start, end.astimezone(UTC).replace(tzinfo=None)


def local_today() -> date:
    return datetime.now(get_settings().tz).date()


def accepted_events(db: Session, user_id: int, day: date) -> list[AttendanceEvent]:
    start, end = day_bounds_utc(day)
    return list(
        db.scalars(
            select(AttendanceEvent)
            .where(
                AttendanceEvent.user_id == user_id,
                AttendanceEvent.status == EventStatus.ACCEPTED,
                AttendanceEvent.ts >= start,
                AttendanceEvent.ts < end,
            )
            .order_by(AttendanceEvent.ts)
        )
    )


def next_event_type(db: Session, user_id: int) -> EventType:
    """Alternate IN/OUT within the local day; the first event of a day is IN."""
    events = accepted_events(db, user_id, local_today())
    if events and events[-1].type == EventType.IN:
        return EventType.OUT
    return EventType.IN


@dataclass
class DayRow:
    day: date
    user_id: int
    emp_code: str
    name: str
    has_phone: bool
    in_time: datetime | None  # local time: first IN of the day
    out_time: datetime | None  # local time: last OUT of the day
    hours: float | None  # total worked (sum of IN->OUT pairs, breaks excluded)
    regular_hours: float | None  # min(hours, REGULAR_HOURS_PER_DAY)
    overtime_hours: float | None  # hours above REGULAR_HOURS_PER_DAY
    status: str  # present / absent / still_in
    in_device_owner: str
    out_device_owner: str
    in_via_other_phone: bool
    out_via_other_phone: bool


def split_hours(hours: float | None) -> tuple[float | None, float | None]:
    """Total worked hours -> (regular, overtime)."""
    if hours is None:
        return None, None
    regular_cap = get_settings().regular_hours_per_day
    return round(min(hours, regular_cap), 2), round(max(hours - regular_cap, 0.0), 2)


def _day_row(u: User, day: date, evs: list[AttendanceEvent]) -> DayRow:
    first_in = next((e for e in evs if e.type == EventType.IN), None)
    outs = [e for e in evs if e.type == EventType.OUT]
    last_out = outs[-1] if outs else None
    if not first_in:
        status = "absent"
    elif evs[-1].type == EventType.IN:
        status = "still_in"
    else:
        status = "present"
    hours = None
    if first_in and last_out and status == "present":
        hours = round(_worked_seconds(evs) / 3600, 2)
    regular, overtime = split_hours(hours)
    return DayRow(
        day=day,
        user_id=u.id,
        emp_code=u.emp_code,
        name=u.name,
        has_phone=u.has_phone,
        in_time=to_local(first_in.ts) if first_in else None,
        out_time=to_local(last_out.ts) if last_out and status == "present" else None,
        hours=hours,
        regular_hours=regular,
        overtime_hours=overtime,
        status=status,
        in_device_owner=first_in.device_owner_name if first_in else "",
        out_device_owner=last_out.device_owner_name if last_out else "",
        in_via_other_phone=bool(first_in and first_in.clocked_by_id != u.id),
        out_via_other_phone=bool(last_out and last_out.clocked_by_id != u.id),
    )


def _accepted_between(db: Session, start: datetime, end: datetime, user_id: int | None = None):
    q = (
        select(AttendanceEvent)
        .where(
            AttendanceEvent.status == EventStatus.ACCEPTED,
            AttendanceEvent.ts >= start,
            AttendanceEvent.ts < end,
        )
        .order_by(AttendanceEvent.ts)
    )
    if user_id is not None:
        q = q.where(AttendanceEvent.user_id == user_id)
    return db.scalars(q).all()


def summarize_day(db: Session, day: date) -> list[DayRow]:
    users = list(
        db.scalars(
            select(User)
            .where(User.active.is_(True), User.role == Role.EMPLOYEE)
            .order_by(User.name)
        )
    )
    start, end = day_bounds_utc(day)
    by_user: dict[int, list[AttendanceEvent]] = {}
    for e in _accepted_between(db, start, end):
        by_user.setdefault(e.user_id, []).append(e)
    return [_day_row(u, day, by_user.get(u.id, [])) for u in users]


def user_history(db: Session, user: User, first: date, last: date) -> list[DayRow]:
    """One row per day for one employee, newest first. Days before the employee was
    created and days after today are left out (they are not 'absent')."""
    joined = to_local(user.created_at).date() if user.created_at else first
    first, last = max(first, joined), min(last, local_today())
    if last < first:
        return []
    start, _ = day_bounds_utc(first)
    _, end = day_bounds_utc(last)
    by_day: dict[date, list[AttendanceEvent]] = {}
    for e in _accepted_between(db, start, end, user.id):
        by_day.setdefault(to_local(e.ts).date(), []).append(e)
    rows, day = [], last
    while day >= first:
        rows.append(_day_row(user, day, by_day.get(day, [])))
        day -= timedelta(days=1)
    return rows


def _worked_seconds(evs: list[AttendanceEvent]) -> float:
    """Sum of IN->OUT pairs, so a lunch break clocked out/in is not counted."""
    total, opened = 0.0, None
    for e in evs:
        if e.type == EventType.IN:
            opened = e.ts
        elif opened is not None:
            total += (e.ts - opened).total_seconds()
            opened = None
    return total
