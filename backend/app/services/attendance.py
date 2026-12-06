"""Day boundaries in the company timezone and the per-employee daily summary."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AttendanceEvent, EventStatus, EventType, Role, SalaryConfig, User, utcnow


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
    """OUT if the employee has an open shift (an IN within MAX_SHIFT_HOURS), else IN.

    Not tied to the calendar day, so a night shift (IN 22:00, OUT 06:00) gets its OUT,
    and a forgotten clock-out from yesterday does not turn today's arrival into an OUT.
    """
    last = db.scalar(
        select(AttendanceEvent)
        .where(AttendanceEvent.user_id == user_id, AttendanceEvent.status == EventStatus.ACCEPTED)
        .order_by(AttendanceEvent.ts.desc())
        .limit(1)
    )
    max_open = timedelta(hours=get_settings().max_shift_hours)
    if last and last.type == EventType.IN and utcnow() - last.ts <= max_open:
        return EventType.OUT
    return EventType.IN


@dataclass
class Shift:
    """One IN and the OUT that closed it (None: never clocked out)."""

    in_ev: AttendanceEvent
    out_ev: AttendanceEvent | None

    @property
    def seconds(self) -> float:
        return (self.out_ev.ts - self.in_ev.ts).total_seconds() if self.out_ev else 0.0

    @property
    def day(self) -> date:
        """A shift belongs to the local day of its clock-in (night shifts included)."""
        return to_local(self.in_ev.ts).date()


def pair_shifts(events: list[AttendanceEvent]) -> list[Shift]:
    """Pair accepted events (sorted by time) into IN->OUT shifts.

    An OUT closes the open IN if it comes within MAX_SHIFT_HOURS; an OUT with no open IN
    belongs to a shift that started before the queried window and is skipped.
    """
    max_open = timedelta(hours=get_settings().max_shift_hours)
    shifts: list[Shift] = []
    open_in: AttendanceEvent | None = None
    for e in events:
        if e.type == EventType.IN:
            if open_in is not None:
                shifts.append(Shift(open_in, None))
            open_in = e
        elif open_in is not None:
            if e.ts - open_in.ts <= max_open:
                shifts.append(Shift(open_in, e))
            else:
                shifts.append(Shift(open_in, None))
            open_in = None
    if open_in is not None:
        shifts.append(Shift(open_in, None))
    return shifts


def shifts_by_day(
    db: Session, first: date, last: date, user_id: int | None = None
) -> dict[int, dict[date, list[Shift]]]:
    """{user_id: {clock-in day: [shifts]}} for shifts that started between first and last.
    Events up to MAX_SHIFT_HOURS after `last` are read so overnight OUTs are found."""
    start, _ = day_bounds_utc(first)
    _, end = day_bounds_utc(last)
    end += timedelta(hours=get_settings().max_shift_hours)
    by_user: dict[int, list[AttendanceEvent]] = {}
    for e in _accepted_between(db, start, end, user_id):
        by_user.setdefault(e.user_id, []).append(e)
    out: dict[int, dict[date, list[Shift]]] = {}
    for uid, evs in by_user.items():
        for sh in pair_shifts(evs):
            if first <= sh.day <= last:
                out.setdefault(uid, {}).setdefault(sh.day, []).append(sh)
    return out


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
    regular_hours: float | None  # min(hours, the employee's shift hours)
    overtime_hours: float | None  # hours above the employee's shift hours
    status: str  # present / absent / still_in
    in_device_owner: str
    out_device_owner: str
    in_via_other_phone: bool
    out_via_other_phone: bool


def shift_hours_by_user(db: Session, user_ids: list[int] | None = None) -> dict[int, float]:
    """Shift length per employee, from their salary rates. Employees not on the payroll
    are missing: use regular_hours_for() to get the default for them."""
    q = select(SalaryConfig.user_id, SalaryConfig.shift_hours)
    if user_ids is not None:
        q = q.where(SalaryConfig.user_id.in_(user_ids))
    return {uid: float(h) for uid, h in db.execute(q)}


def regular_hours_for(db: Session, user_id: int) -> float:
    return shift_hours_by_user(db, [user_id]).get(user_id, get_settings().regular_hours_per_day)


def split_hours(hours: float | None, regular_cap: float | None = None
                ) -> tuple[float | None, float | None]:
    """Total worked hours -> (regular, overtime)."""
    if hours is None:
        return None, None
    if regular_cap is None:
        regular_cap = get_settings().regular_hours_per_day
    return round(min(hours, regular_cap), 2), round(max(hours - regular_cap, 0.0), 2)


def _day_row(u: User, day: date, shifts: list[Shift], regular_cap: float | None = None) -> DayRow:
    first_in = shifts[0].in_ev if shifts else None
    last_out = shifts[-1].out_ev if shifts else None
    if not shifts:
        status = "absent"
    elif last_out is None:
        status = "still_in"
    else:
        status = "present"
    hours = None
    if status == "present":
        hours = round(sum(sh.seconds for sh in shifts) / 3600, 2)
    regular, overtime = split_hours(hours, regular_cap)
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
    by_user = shifts_by_day(db, day, day)
    caps = shift_hours_by_user(db)
    return [_day_row(u, day, by_user.get(u.id, {}).get(day, []), caps.get(u.id)) for u in users]


def user_history(db: Session, user: User, first: date, last: date) -> list[DayRow]:
    """One row per day for one employee, newest first. Days before the employee was
    created (or their first attendance, if imported from earlier) and days after today
    are left out (they are not 'absent')."""
    joined = to_local(user.created_at).date() if user.created_at else first
    earliest = db.scalar(select(func.min(AttendanceEvent.ts)).where(
        AttendanceEvent.user_id == user.id, AttendanceEvent.status == EventStatus.ACCEPTED))
    if earliest is not None:
        joined = min(joined, to_local(earliest).date())
    first, last = max(first, joined), min(last, local_today())
    if last < first:
        return []
    by_day = shifts_by_day(db, first, last, user.id).get(user.id, {})
    cap = regular_hours_for(db, user.id)
    rows, day = [], last
    while day >= first:
        rows.append(_day_row(user, day, by_day.get(day, []), cap))
        day -= timedelta(days=1)
    return rows
