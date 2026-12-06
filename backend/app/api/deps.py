from datetime import UTC, date

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Device, Role, User
from app.schemas import DeviceOut, HistoryDayOut, HistoryOut, UserOut
from app.services.attendance import local_today, regular_hours_for, user_history

MAX_HISTORY_DAYS = 366


def user_out(u: User) -> UserOut:
    out = UserOut.model_validate(u)
    out.enrolled = bool(u.encodings)
    out.has_password = bool(u.password_hash)
    out.totp_enabled = bool(u.totp_secret)
    return out


def device_out(d: Device) -> DeviceOut:
    out = DeviceOut.model_validate(d)
    out.owner_name = d.owner.name if d.owner else ""
    out.owner_emp_code = d.owner.emp_code if d.owner else ""
    out.owner_is_admin = bool(d.owner and d.owner.role == Role.ADMIN)
    out.registered_at = d.registered_at.replace(tzinfo=UTC)  # stored as naive UTC
    return out


def history_range(from_: date | None, to: date | None) -> tuple[date, date]:
    """Default: the current month up to today."""
    today = local_today()
    to = to or today
    from_ = from_ or to.replace(day=1)
    if to < from_:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "'to' is before 'from'")
    if (to - from_).days >= MAX_HISTORY_DAYS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Max {MAX_HISTORY_DAYS} days"
        )
    return from_, to


def history_out(db: Session, user: User, from_: date, to: date) -> HistoryOut:
    rows = user_history(db, user, from_, to)
    worked = [r for r in rows if r.hours is not None]
    return HistoryOut(
        user_id=user.id,
        emp_code=user.emp_code,
        name=user.name,
        from_date=from_,
        to_date=to,
        regular_hours_per_day=regular_hours_for(db, user.id),
        days_present=sum(r.status != "absent" for r in rows),
        days_absent=sum(r.status == "absent" for r in rows),
        total_hours=round(sum(r.hours for r in worked), 2),
        regular_hours=round(sum(r.regular_hours for r in worked), 2),
        overtime_hours=round(sum(r.overtime_hours for r in worked), 2),
        days=[
            HistoryDayOut(
                date=r.day,
                status=r.status,
                in_time=r.in_time,
                out_time=r.out_time,
                hours=r.hours,
                regular_hours=r.regular_hours,
                overtime_hours=r.overtime_hours,
            )
            for r in rows
        ],
    )


def photo_url(u: User) -> str | None:
    return f"/users/{u.id}/photo" if u.encodings else None
