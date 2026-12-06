"""Add made-up attendance for one employee, for testing the history and salary screens.

Usage:
    python -m scripts.fake_attendance EMP001                      # 1st of last month .. yesterday
    python -m scripts.fake_attendance EMP001 2026-11-01 2026-11-30
    python -m scripts.fake_attendance EMP001 --clear              # remove this script's events

Each working day gets one clock-in around 9:00 and a clock-out 6-11 hours later, so some
days are full shifts with overtime and some are short. About 1 day in 10 is absent, one
Sunday a month is worked, and one day is left without a clock-out (to show the warning).
Days that already have real attendance are skipped. The events are marked "fake data"
(device owner), so --clear removes exactly these and never real clock-ins.
Not for production databases.
"""

import random
import sys
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import delete, func, select

from app.core.config import get_settings
from app.db import SessionLocal
from app.models import AttendanceEvent, EventStatus, EventType, User
from app.services.attendance import day_bounds_utc, local_today

MARK = "fake data"


def _utc(day: date, minutes: int) -> datetime:
    """Local day + minutes after midnight -> naive UTC (as stored)."""
    local = datetime.combine(day, time(0), tzinfo=get_settings().tz) + timedelta(minutes=minutes)
    return local.astimezone(UTC).replace(tzinfo=None)


def _event(user: User, typ: EventType, ts: datetime) -> AttendanceEvent:
    return AttendanceEvent(user_id=user.id, clocked_by_id=user.id, device_pk=None,
                           device_owner_name=MARK, type=typ, status=EventStatus.ACCEPTED,
                           ts=ts, liveness="fake")


def main() -> None:
    args = sys.argv[1:]
    if not args or len(args) > 3:
        sys.exit(__doc__)
    emp_code = args[0]
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.emp_code == emp_code))
        if not user:
            sys.exit(f"No user with employee number {emp_code}")

        if args[1:] == ["--clear"]:
            n = db.execute(delete(AttendanceEvent).where(
                AttendanceEvent.user_id == user.id, AttendanceEvent.device_owner_name == MARK)
            ).rowcount
            db.commit()
            print(f"Removed {n} fake events of {user.name} ({emp_code}).")
            return

        today = local_today()
        yesterday = today - timedelta(days=1)
        first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        last = yesterday
        if len(args) >= 2:
            first = date.fromisoformat(args[1])
        if len(args) == 3:
            last = date.fromisoformat(args[2])
        last = min(last, yesterday)  # no made-up future (or today's open) attendance
        if last < first:
            sys.exit("Nothing to add: the range must end before today.")

        rnd = random.Random(f"{emp_code}-{first}-{last}")  # same input -> same data
        added = days = new_days = 0
        sundays_worked: set[tuple[int, int]] = set()
        missing_out_done = False
        day = first
        while day <= last:
            start, end = day_bounds_utc(day)
            has_real = db.scalar(select(func.count(AttendanceEvent.id)).where(
                AttendanceEvent.user_id == user.id,
                AttendanceEvent.ts >= start, AttendanceEvent.ts < end))
            month = (day.year, day.month)
            sunday = day.weekday() == 6
            # Draw every day's values whatever is in the database, so a rerun makes the
            # same choices (and adds nothing where it already added).
            r, clock_in = rnd.random(), 8 * 60 + 30 + rnd.randint(0, 60)  # 8:30 - 9:30
            hours = rnd.choice([6, 7.5, 8, 8.5, 9, 9, 9.5, 10, 10.5, 11])
            work = (sunday and month not in sundays_worked and r < 0.5) or (not sunday and r > 0.1)
            if work and sunday:
                sundays_worked.add(month)
            if work and has_real:
                days += 1  # keeps the missing clock-out on the same day
            elif work:
                db.add(_event(user, EventType.IN, _utc(day, clock_in)))
                added += 1
                # One day without a clock-out, mid-range, to show the warning
                if not missing_out_done and days == 10:
                    missing_out_done = True
                else:
                    db.add(_event(user, EventType.OUT, _utc(day, clock_in + int(hours * 60))))
                    added += 1
                days += 1
                new_days += 1
            day += timedelta(days=1)
        db.commit()
        print(f"Added {added} fake events on {new_days} days for {user.name} ({emp_code}), "
              f"{first} .. {last}. Remove them with: python -m scripts.fake_attendance "
              f"{emp_code} --clear")


if __name__ == "__main__":
    main()
