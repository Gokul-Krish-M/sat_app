"""Monthly attendance sheet (CSV): export and import.

The layout follows the company's paper/Sheets register, one row per employee:

    NAMES, 1 in, 1 out, 1 diff, 1 shift, 1 overtime, 2 in, ..., <last day> overtime,
    REMARK, TOTAL HOURS, TOTAL SHIFT, TOTAL OVERTIME

"in"/"out" are clock times ("9:30 am", "21:15"), "diff" the hours worked as a decimal
(10:55 am -> 9:30 pm = 10.58), "shift" 1 when diff reaches the employee's shift length,
and "overtime" the hours above it (all of a short day is overtime, as on the salary
slip). A last row without a name marks Sundays and holidays under each day's "in"
column and holds the grand totals.

Import reads the in/out times only (diff is used to tell 7:00 from 19:00 when a time has
no am/pm); shifts and overtime are always recalculated with the employee's shift hours.
Imported clock events are marked IMPORT_MARK, so importing the same month again
replaces them, and app check-ins (face) are never touched.
"""

import calendar
import csv
import io
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    AttendanceEvent,
    EventStatus,
    EventType,
    Role,
    SalaryConfig,
    SalarySlip,
    User,
)
from app.services.attendance import local_today, shifts_by_day, to_local
from app.services.employees import next_emp_code
from app.services.salary import SHIFT_HOURS, day_figures, holidays_between

IMPORT_MARK = "CSV import"  # AttendanceEvent.device_owner_name of imported events
FIELDS = ("in", "out", "diff", "shift", "overtime")
TOTAL_COLUMNS = ["REMARK", "TOTAL HOURS", "TOTAL SHIFT", "TOTAL OVERTIME"]
CENT = Decimal("0.01")
ZERO = Decimal("0")
MAX_IMPORT_BYTES = 2 * 1024 * 1024
DIFF_TOLERANCE_MIN = 2  # diff is rounded to 0.01 h (36 s); allow a little more
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: str) -> str:
    """Stop Excel/Sheets from running a name like '=HYPERLINK(...)' as a formula."""
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value


def _num(d: Decimal) -> str:
    return f"{d.quantize(CENT, rounding=ROUND_HALF_UP):.2f}"


def _clock(dt: datetime) -> str:
    """9:05 am / 12:30 pm, as written in the register."""
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'am' if dt.hour < 12 else 'pm'}"


def _hours(seconds: float) -> Decimal:
    return (Decimal(seconds) / Decimal(3600)).quantize(CENT, rounding=ROUND_HALF_UP)


def shift_hours_map(db: Session) -> dict[int, Decimal]:
    return {uid: h for uid, h in db.execute(select(SalaryConfig.user_id, SalaryConfig.shift_hours))}


# ------------------------------------------------------------------ export


def header(n_days: int) -> list[str]:
    cols = ["NAMES"]
    for d in range(1, n_days + 1):
        cols += [f"{d} {f}" for f in FIELDS]
    return cols + TOTAL_COLUMNS


def month_csv(db: Session, year: int, month: int) -> str:
    n_days = calendar.monthrange(year, month)[1]
    first, last = date(year, month, 1), date(year, month, n_days)
    by_user = shifts_by_day(db, first, last)
    caps = shift_hours_map(db)
    users = list(db.scalars(
        select(User)
        .where(User.role == Role.EMPLOYEE,
               or_(User.active.is_(True), User.id.in_(list(by_user) or [-1])))
        .order_by(User.name)
    ))

    buf = io.StringIO()
    buf.write("﻿")  # BOM so Excel opens UTF-8 names correctly
    w = csv.writer(buf)
    w.writerow(header(n_days))
    grand = [ZERO, ZERO, ZERO]
    for u in users:
        days = by_user.get(u.id, {})
        cap = caps.get(u.id, SHIFT_HOURS)
        row, totals, no_out = [_cell(u.name)], [ZERO, ZERO, ZERO], []
        for d in range(1, n_days + 1):
            shifts = days.get(date(year, month, d), [])
            closed = [s for s in shifts if s.out_ev is not None]
            hours = _hours(sum(s.seconds for s in closed))
            n_shifts, ot = day_figures(hours, cap) if hours > 0 else (0, ZERO)
            if len(closed) < len(shifts):
                no_out.append(str(d))
            row += [
                _clock(to_local(shifts[0].in_ev.ts)) if shifts else "",
                _clock(to_local(closed[-1].out_ev.ts)) if closed else "",
                _num(hours), _num(Decimal(n_shifts)), _num(ot),
            ]
            totals = [totals[0] + hours, totals[1] + n_shifts, totals[2] + ot]
        remark = f"No clock-out on {', '.join(no_out)}" if no_out else ""
        w.writerow(row + [remark] + [_num(t) for t in totals])
        grand = [g + t for g, t in zip(grand, totals)]

    holidays = holidays_between(db, first, last)
    footer = [""]
    for d in range(1, n_days + 1):
        day = date(year, month, d)
        note = holidays.get(day) or ("SUNDAY" if day.weekday() == calendar.SUNDAY else "")
        footer += [_cell(note), "", "", "", ""]
    w.writerow(footer + ["TOTAL:"] + [_num(g) for g in grand])
    return buf.getvalue()


# ------------------------------------------------------------------ import

_TIME = re.compile(r"^(\d{1,2})\s*[:.]\s*(\d{2})(?:\s*:\s*\d{2})?\s*(?:([ap])\.?\s*m?\.?)?$", re.I)
_DAY_COL = re.compile(r"^\s*(\d{1,2})\s+(in|out|diff|shift|overtime)\s*$", re.I)


class SheetError(ValueError):
    pass


def parse_time(raw: str) -> list[int]:
    """A clock time -> the minutes after midnight it can mean, most likely first.
    "7:00 pm" -> [1140]; "19:00" -> [1140]; "7:00" (no am/pm) -> [420, 1140]."""
    m = _TIME.match(raw.strip())
    if not m:
        raise SheetError(f"'{raw}' is not a time")
    h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
    if mi > 59 or h > 23 or (ap and not 1 <= h <= 12):
        raise SheetError(f"'{raw}' is not a time")
    if ap:
        return [(h % 12 + (12 if ap == "p" else 0)) * 60 + mi]
    if 1 <= h <= 11:
        return [h * 60 + mi, (h + 12) * 60 + mi]
    if h == 12:
        return [h * 60 + mi, mi]
    return [h * 60 + mi]


def _norm(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


@dataclass
class DayEntry:
    day: date
    start: datetime  # local, timezone-aware
    minutes: int | None  # None: no clock-out


@dataclass
class Issue:
    """A day the admin can fix in the app (times missing, unreadable or not matching)."""

    day: int
    in_raw: str
    out_raw: str
    diff_raw: str
    message: str


@dataclass
class SheetRow:
    index: int  # position among the employee rows, used to address fixes
    name: str
    entries: list[DayEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    fixed: list[int] = field(default_factory=list)  # days whose times came from a fix

    def note(self, d: int, cells: tuple[str, str, str], msg: str) -> None:
        self.warnings.append(f"Day {d}: {msg}")
        self.issues.append(Issue(d, *cells, message=msg))


@dataclass
class Sheet:
    rows: list[SheetRow]
    warnings: list[str]


def _pick(in_raw: str, out_raw: str, diff: Decimal | None, max_minutes: int
          ) -> tuple[int, int, str | None]:
    """(start minute, worked minutes, warning) for one day's in/out cells."""
    ins, outs = parse_time(in_raw), parse_time(out_raw)
    combos = []
    for i, a in enumerate(ins):
        for j, b in enumerate(outs):
            dur = (b - a) % 1440  # out before in: the next morning (night shift)
            if 0 < dur <= max_minutes:
                combos.append((i + j, a, dur))
    if not combos:
        raise SheetError(f"{in_raw} to {out_raw} is not a shift of up to "
                         f"{max_minutes // 60} hours")
    if diff is not None and diff > 0:
        want = float(diff) * 60
        best = min(combos, key=lambda c: (abs(c[2] - want), c[0]))
        if abs(best[2] - want) <= DIFF_TOLERANCE_MIN:
            return best[1], best[2], None
        first = min(combos, key=lambda c: c[0])
        return first[1], first[2], (f"{in_raw} to {out_raw} is {first[2] / 60:.2f} h but "
                                    f"diff says {diff}; the times were used")
    first = min(combos, key=lambda c: c[0])
    return first[1], first[2], None


Fixes = dict[tuple[int, int], tuple[str, str]]  # (row index, day) -> (in, out)


def parse_sheet(data: bytes, year: int, month: int, fixes: Fixes | None = None) -> Sheet:
    """fixes: in/out times typed in the app for some days. They replace the file's cells
    for those days ("" and "" = absent); the file's diff is not used for them."""
    fixes = fixes or {}
    if len(data) > MAX_IMPORT_BYTES:
        raise SheetError("The file is too big (max 2 MB)")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    rows = list(csv.reader(io.StringIO(text)))
    head_at = next((i for i, r in enumerate(rows)
                    if r and _norm(r[0]) in ("NAMES", "NAME")), None)
    if head_at is None:
        raise SheetError("No header row found: the first column must be titled NAMES")
    cols: dict[tuple[int, str], int] = {}
    for idx, title in enumerate(rows[head_at]):
        m = _DAY_COL.match(title)
        if m:
            cols[(int(m.group(1)), m.group(2).lower())] = idx
    n_days = calendar.monthrange(year, month)[1]
    days = sorted({d for d, _ in cols})
    if not any((d, "in") in cols and (d, "out") in cols for d in days):
        raise SheetError("No day columns found (expected '1 in', '1 out', ...)")

    tz = get_settings().tz
    max_minutes = get_settings().max_shift_hours * 60
    sheet_warnings: list[str] = []
    out: list[SheetRow] = []

    def get(r: list[str], d: int, f: str) -> str:
        i = cols.get((d, f))
        return r[i].strip() if i is not None and i < len(r) else ""

    extra_days_used = set()
    index = -1
    for r in rows[head_at + 1:]:
        name = r[0].strip() if r else ""
        if not name or _norm(name).startswith("TOTAL"):
            continue  # notes / Sunday-holiday row / totals
        index += 1
        sr = SheetRow(index=index, name=name)
        row_fixes = {d: v for (i, d), v in fixes.items() if i == index and 1 <= d <= n_days}
        for d in sorted(set(days) | set(row_fixes)):
            in_raw, out_raw = get(r, d, "in"), get(r, d, "out")
            diff_raw = get(r, d, "diff")
            cells = (in_raw, out_raw, diff_raw)
            if d in row_fixes:
                in_raw, out_raw = (v.strip() for v in row_fixes[d])
                diff_raw = ""
                sr.fixed.append(d)
            try:
                diff = Decimal(diff_raw) if diff_raw else None
            except ArithmeticError:
                diff = None
            if not in_raw and not out_raw:
                if diff and diff > 0 and d <= n_days:
                    sr.note(d, cells, f"{diff_raw} hours but no in/out times, skipped "
                                      "(add the times to import it)")
                continue
            if d > n_days:
                extra_days_used.add(d)
                continue
            day = date(year, month, d)
            try:
                if not in_raw:
                    sr.note(d, cells, f"clock-out {out_raw} without a clock-in, skipped")
                    continue
                if not out_raw:
                    start = parse_time(in_raw)[0]
                    sr.entries.append(DayEntry(day, _at(day, start, tz), None))
                    sr.note(d, cells, "no clock-out")
                    continue
                start, minutes, warn = _pick(in_raw, out_raw, diff, max_minutes)
                sr.entries.append(DayEntry(day, _at(day, start, tz), minutes))
                if warn:
                    sr.note(d, cells, warn)
            except SheetError as e:
                sr.note(d, cells, f"{e}, skipped")
        out.append(sr)
    if extra_days_used:
        sheet_warnings.append(
            f"Day {', '.join(map(str, sorted(extra_days_used)))} is not in "
            f"{calendar.month_name[month]} {year}; those columns were ignored")
    if not out:
        raise SheetError("No employee rows found below the header")
    return Sheet(out, sheet_warnings)


def _at(day: date, minute: int, tz) -> datetime:
    return datetime.combine(day, time(0), tzinfo=tz) + timedelta(minutes=minute)


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None)


# ------------------------------------------------------------------ plan / apply


@dataclass
class RowResult:
    index: int
    name: str
    status: str  # matched / new / not_found / ambiguous
    user: User | None = None
    emp_code: str | None = None
    entries: list[DayEntry] = field(default_factory=list)
    days: int = 0
    hours: Decimal = ZERO
    shifts: int = 0
    overtime: Decimal = ZERO
    warnings: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    fixed: list[int] = field(default_factory=list)


def _match(db: Session) -> dict[str, list[User]]:
    users = db.scalars(select(User).where(User.role == Role.EMPLOYEE, User.active.is_(True)))
    by_key: dict[str, list[User]] = {}
    for u in users:
        by_key.setdefault(_norm(u.name), []).append(u)
        by_key.setdefault(_norm(u.emp_code), []).append(u)
    return by_key


def plan(db: Session, sheet: Sheet, year: int, month: int, create_missing: bool
         ) -> list[RowResult]:
    """What an import would do. Nothing is written."""
    by_key = _match(db)
    caps = shift_hours_map(db)
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    existing = shifts_by_day(db, first, last)
    today = local_today()
    finalized = set(db.scalars(select(SalarySlip.user_id).where(
        SalarySlip.year == year, SalarySlip.month == month, SalarySlip.status == "finalized")))
    seen: set[int] = set()
    results = []
    for sr in sheet.rows:
        found = by_key.get(_norm(sr.name), [])
        found = list({u.id: u for u in found}.values())
        res = RowResult(index=sr.index, name=sr.name, status="matched",
                        warnings=list(sr.warnings), issues=list(sr.issues),
                        fixed=list(sr.fixed))
        if len(found) > 1:
            res.status = "ambiguous"
            res.warnings.insert(0, "More than one employee has this name: write the "
                                   "employee number (EMP...) in the NAMES column instead")
        elif not found:
            res.status = "new" if create_missing else "not_found"
        else:
            res.user, res.emp_code = found[0], found[0].emp_code
            if res.user.id in seen:
                res.status = "duplicate"
                res.warnings.insert(0, "This employee is already in an earlier row; "
                                       "this row was skipped")
            seen.add(res.user.id)
        if res.status not in ("matched", "new"):
            results.append(res)
            continue

        cap = caps.get(res.user.id, SHIFT_HOURS) if res.user else SHIFT_HOURS
        app_days = {}
        if res.user:
            app_days = {d: shs for d, shs in existing.get(res.user.id, {}).items()
                        if any(s.in_ev.device_owner_name != IMPORT_MARK for s in shs)}
            if res.user.id in finalized:
                res.warnings.append("This month's salary is already finalized; the slip "
                                    "will not change")
        for e in sr.entries:
            if e.day >= today:
                res.warnings.append(f"Day {e.day.day}: today or later, skipped")
                continue
            if e.day in app_days or (res.user and _app_events_during(db, res.user.id, e)):
                res.warnings.append(f"Day {e.day.day}: already has check-ins from the app, "
                                    "skipped")
                continue
            res.entries.append(e)
            res.days += 1
            if e.minutes:
                h = _hours(e.minutes * 60)
                n, ot = day_figures(h, cap)
                res.hours += h
                res.shifts += n
                res.overtime += ot
        results.append(res)
    return results


def _app_events_during(db: Session, user_id: int, e: DayEntry) -> bool:
    """An app (not imported) check-in between this entry's clock-in and clock-out."""
    start = _utc(e.start)
    end = start + timedelta(minutes=e.minutes or 0)
    return db.scalar(select(AttendanceEvent.id).where(
        AttendanceEvent.user_id == user_id,
        AttendanceEvent.status == EventStatus.ACCEPTED,
        AttendanceEvent.device_owner_name != IMPORT_MARK,
        AttendanceEvent.ts >= start, AttendanceEvent.ts <= end).limit(1)) is not None


def apply(db: Session, results: list[RowResult], year: int, month: int, admin: User) -> None:
    """Write the plan: replace this month's imported events of every employee in the
    sheet, add new employees (no phone) for unknown names when asked. Caller commits."""
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    existing = shifts_by_day(db, first, last)
    for res in results:
        if res.status == "new":
            user = User(emp_code=next_emp_code(db), name=res.name.strip()[:120],
                        mobile=None, role=Role.EMPLOYEE, has_phone=False, password_hash=None)
            db.add(user)
            db.flush()
            res.user, res.emp_code = user, user.emp_code
        elif res.status != "matched":
            continue
        uid = res.user.id
        for shifts in existing.get(uid, {}).values():
            for s in shifts:
                if s.in_ev.device_owner_name == IMPORT_MARK:
                    db.delete(s.in_ev)
                    if s.out_ev is not None and s.out_ev.device_owner_name == IMPORT_MARK:
                        db.delete(s.out_ev)
        for e in res.entries:
            start = _utc(e.start)
            db.add(_event(uid, admin.id, EventType.IN, start))
            if e.minutes:
                db.add(_event(uid, admin.id, EventType.OUT,
                              start + timedelta(minutes=e.minutes)))


def _event(user_id: int, admin_id: int, typ: EventType, ts: datetime) -> AttendanceEvent:
    return AttendanceEvent(user_id=user_id, clocked_by_id=admin_id, device_pk=None,
                           device_owner_name=IMPORT_MARK, type=typ,
                           status=EventStatus.ACCEPTED, ts=ts, liveness="import")
