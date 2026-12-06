"""Attendance -> salary.

Day rules (per employee, per working day = the local day of the clock-in):
* worked hours = sum of completed IN->OUT shifts (overnight shifts included);
* worked >= shift hours -> 1 shift, overtime = worked - shift hours;
* worked <  shift hours -> 0 shifts, overtime = worked (the whole time is paid as overtime).
Shift hours are set per employee with the salary rates (default 8).

Month: basic = shifts x daily wage; transport = monthly allowance;
national holidays / Sundays = days worked on them x 200 (only for eligible employees);
overtime = overtime hours x OT rate; total = sum.

All money is Decimal, rounded half-up to the paisa. The app does the same arithmetic in
integers, so both sides always agree.
"""

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.locks import named_lock
from app.models import Holiday, MonthlyAttendance, SalaryConfig, User, WorkDay, utcnow
from app.services.attendance import local_today, shifts_by_day

SHIFT_HOURS = Decimal("8")  # default shift length
MIN_SHIFT_HOURS, MAX_SHIFT_HOURS = Decimal("1"), Decimal("24")
ZERO = Decimal("0")
CENT = Decimal("0.01")
MILLI = Decimal("0.001")

# (key, label on the slip)
LINES = [
    ("days", "Basic Pay"),
    ("transport", "Transport"),
    ("holidays", "National Holidays"),
    ("sundays", "Sundays"),
    ("overtime", "Over Time"),
]
LINE_KEYS = [k for k, _ in LINES]
LABELS = dict(LINES)

# Validation limits for admin-entered values.
MAX_QUANTITY = {"days": Decimal("31"), "holidays": Decimal("31"), "sundays": Decimal("31"),
                "overtime": Decimal("744")}  # 31 days x 24 h
MAX_RATE = Decimal("1000000")
MAX_TRANSPORT = Decimal("10000000")


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def day_figures(worked_hours: Decimal, shift_hours: Decimal = SHIFT_HOURS) -> tuple[int, Decimal]:
    """(shifts, overtime hours) for one day's worked hours."""
    if worked_hours >= shift_hours:
        return 1, worked_hours - shift_hours
    return 0, worked_hours


def shift_hours_of(db: Session, user_id: int) -> Decimal:
    """The employee's shift length (default 8 h when not on the payroll yet)."""
    v = db.scalar(select(SalaryConfig.shift_hours).where(SalaryConfig.user_id == user_id))
    return Decimal(v) if v is not None else SHIFT_HOURS


# ---------------------------------------------------------------- attendance


@dataclass
class MonthData:
    summary: MonthlyAttendance
    days: list[WorkDay]


def month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def holidays_between(db: Session, first: date, last: date) -> dict[date, str]:
    return {
        h.day: h.name
        for h in db.scalars(select(Holiday).where(Holiday.day >= first, Holiday.day <= last))
    }


def refresh_month(db: Session, user: User, year: int, month: int) -> MonthData:
    """Recompute and store the employee's WorkDay rows and monthly totals from the
    original clock events. Derived data only: clock events are never modified."""
    first, last = month_range(year, month)
    holidays = holidays_between(db, first, last)
    shifts = shifts_by_day(db, first, last, user.id).get(user.id, {})
    shift_hours = shift_hours_of(db, user.id)
    with named_lock(db, f"salary:{user.id}"):
        db.execute(delete(WorkDay).where(
            WorkDay.user_id == user.id, WorkDay.day >= first, WorkDay.day <= last))
        rows = []
        for day in sorted(shifts):
            day_shifts = shifts[day]
            seconds = sum(sh.seconds for sh in day_shifts)
            hours = (Decimal(seconds) / Decimal(3600)).quantize(CENT, rounding=ROUND_HALF_UP)
            n_shifts, ot = day_figures(hours, shift_hours)
            closed = [sh for sh in day_shifts if sh.out_ev is not None]
            rows.append(WorkDay(
                user_id=user.id,
                day=day,
                first_in=day_shifts[0].in_ev.ts,
                last_out=closed[-1].out_ev.ts if closed else None,
                worked_hours=hours,
                shifts=n_shifts,
                overtime_hours=ot,
                is_sunday=day.weekday() == calendar.SUNDAY,
                is_holiday=day in holidays,
                missing_out=any(sh.out_ev is None for sh in day_shifts),
                computed_at=utcnow(),
            ))
        db.add_all(rows)

        worked = [r for r in rows if r.worked_hours > 0]
        summary = db.scalar(select(MonthlyAttendance).where(
            MonthlyAttendance.user_id == user.id,
            MonthlyAttendance.year == year,
            MonthlyAttendance.month == month,
        ))
        if summary is None:
            summary = MonthlyAttendance(user_id=user.id, year=year, month=month)
            db.add(summary)
        summary.days_worked = len(worked)
        summary.shifts = sum(r.shifts for r in rows)
        summary.total_hours = sum((r.worked_hours for r in rows), ZERO)
        summary.overtime_hours = sum((r.overtime_hours for r in rows), ZERO)
        summary.sundays_worked = sum(1 for r in worked if r.is_sunday)
        summary.holidays_worked = sum(1 for r in worked if r.is_holiday)
        summary.missing_out_days = sum(1 for r in rows if r.missing_out)
        summary.computed_at = utcnow()
        db.commit()
    return MonthData(summary=summary, days=rows)


# ---------------------------------------------------------------- slip lines


def config_values(c: SalaryConfig) -> dict:
    """Snapshot of an employee's rates, normalised to the stored precision so every
    snapshot of the same rate reads the same ('830.000', never '830')."""
    def r(x) -> str:
        return str(Decimal(x).quantize(MILLI))

    return {
        "daily_wage": r(c.daily_wage),
        "shift_hours": str(Decimal(c.shift_hours if c.shift_hours is not None else SHIFT_HOURS)
                           .quantize(CENT)),
        "transport": str(Decimal(c.transport).quantize(CENT)),
        "ot_rate": r(c.ot_rate),
        "sunday_rate": r(c.sunday_rate),
        "holiday_rate": r(c.holiday_rate),
        "sunday_eligible": c.sunday_eligible,
        "holiday_eligible": c.holiday_eligible,
    }


def summary_values(s: MonthlyAttendance) -> dict:
    return {
        "days_worked": s.days_worked,
        "shifts": s.shifts,
        "total_hours": str(s.total_hours),
        "overtime_hours": str(s.overtime_hours),
        "sundays_worked": s.sundays_worked,
        "holidays_worked": s.holidays_worked,
        "missing_out_days": s.missing_out_days,
    }


def auto_lines(cfg: dict, summ: dict) -> dict[str, dict]:
    """Values calculated from attendance and the employee's rates (before any edit)."""
    d = Decimal
    sun_ok, hol_ok = cfg["sunday_eligible"], cfg["holiday_eligible"]
    return {
        "days": {"quantity": d(summ["shifts"]), "rate": d(cfg["daily_wage"])},
        "transport": {"amount": d(cfg["transport"])},
        "holidays": {"quantity": d(summ["holidays_worked"]) if hol_ok else ZERO,
                     "rate": d(cfg["holiday_rate"]) if hol_ok else ZERO},
        "sundays": {"quantity": d(summ["sundays_worked"]) if sun_ok else ZERO,
                    "rate": d(cfg["sunday_rate"]) if sun_ok else ZERO},
        "overtime": {"quantity": d(summ["overtime_hours"]), "rate": d(cfg["ot_rate"])},
    }


def _bad(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, msg)


def parse_value(raw, places: int, maximum: Decimal, what: str) -> Decimal:
    """Strict decimal: a number, >= 0, <= maximum, at most `places` decimals."""
    if isinstance(raw, bool) or raw is None:
        raise _bad(f"{what}: enter a number")
    try:
        v = Decimal(str(raw).strip())
    except InvalidOperation:
        raise _bad(f"{what}: '{raw}' is not a number")
    if not v.is_finite():
        raise _bad(f"{what}: enter a number")
    if v < 0:
        raise _bad(f"{what}: cannot be negative")
    if v > maximum:
        raise _bad(f"{what}: cannot be more than {maximum}")
    if v != v.quantize(Decimal(1).scaleb(-places)):
        raise _bad(f"{what}: at most {places} decimal places")
    return v.quantize(Decimal(1).scaleb(-places)) if places else v


def normalize_overrides(raw: dict | None) -> dict[str, dict[str, Decimal]]:
    """Validate admin edits. Allowed: quantity/rate for days, holidays, sundays,
    overtime; amount for transport."""
    out: dict[str, dict[str, Decimal]] = {}
    for key, fields in (raw or {}).items():
        if key not in LABELS:
            raise _bad(f"Unknown line '{key}'")
        if not isinstance(fields, dict):
            raise _bad(f"{LABELS[key]}: invalid value")
        allowed = {"amount"} if key == "transport" else {"quantity", "rate"}
        clean: dict[str, Decimal] = {}
        for field, value in fields.items():
            if field not in allowed:
                raise _bad(f"{LABELS[key]}: '{field}' cannot be edited")
            if value is None:  # cleared -> back to the calculated value
                continue
            label = f"{LABELS[key]} {field}"
            if field == "quantity":
                clean[field] = parse_value(value, 2, MAX_QUANTITY[key], label)
            elif field == "rate":
                clean[field] = parse_value(value, 3, MAX_RATE, label)
            else:
                clean[field] = parse_value(value, 2, MAX_TRANSPORT, label)
        if clean:
            out[key] = clean
    return out


@dataclass
class Calculation:
    lines: list[dict]  # for storage / API, decimal strings
    total: Decimal
    words: str


def calculate(cfg: dict, summ: dict, overrides: dict[str, dict[str, Decimal]]) -> Calculation:
    auto = auto_lines(cfg, summ)
    lines, total = [], ZERO
    for key in LINE_KEYS:
        a = auto[key]
        o = overrides.get(key, {})
        if key == "transport":
            amount = money(o.get("amount", a["amount"]))
            line = {"key": key, "label": LABELS[key], "quantity": None, "rate": None,
                    "amount": str(amount), "auto_quantity": None, "auto_rate": None,
                    "auto_amount": str(money(a["amount"])), "edited": sorted(o)}
        else:
            qty = o.get("quantity", a["quantity"])
            rate = o.get("rate", a["rate"])
            amount = money(qty * rate)
            if key in ("sundays", "holidays") and amount != 0:
                eligible = cfg["sunday_eligible" if key == "sundays" else "holiday_eligible"]
                if not eligible:
                    raise _bad(f"{LABELS[key]}: this employee is not eligible; the amount "
                               "must be zero (change eligibility in the salary rates)")
            line = {"key": key, "label": LABELS[key], "quantity": str(qty), "rate": str(rate),
                    "amount": str(amount), "auto_quantity": str(a["quantity"]),
                    "auto_rate": str(a["rate"]),
                    "auto_amount": str(money(a["quantity"] * a["rate"])), "edited": sorted(o)}
        total += amount
        lines.append(line)
    total = money(total)
    return Calculation(lines=lines, total=total, words=amount_in_words(total))


# ---------------------------------------------------------------- words

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
         "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
         "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_100(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _below_1000(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(_ONES[n // 100] + " Hundred")
    if n % 100:
        parts.append(_below_100(n % 100))
    return " ".join(parts)


def _indian(n: int) -> str:
    """Indian grouping: crore, lakh, thousand, hundred."""
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append(_indian(crore) + " Crore")
    if lakh:
        parts.append(_below_100(lakh) + " Lakh")
    if thousand:
        parts.append(_below_100(thousand) + " Thousand")
    if n:
        parts.append(_below_1000(n))
    return " ".join(parts)


def amount_in_words(amount: Decimal) -> str:
    """12345.50 -> 'Rupees Twelve Thousand Three Hundred Forty Five and Fifty Paise Only'."""
    amount = money(amount)
    rupees = int(amount)
    paise = int((amount - rupees) * 100)
    words = f"Rupees {_indian(rupees)}"
    if paise:
        words += f" and {_below_100(paise)} Paise"
    return words + " Only"


# ---------------------------------------------------------------- checks


def check_month(year: int, month: int) -> None:
    if not 2020 <= year <= 2100 or not 1 <= month <= 12:
        raise _bad("Invalid month")
    today = local_today()
    if (year, month) > (today.year, today.month):
        raise _bad("This month has not started yet")
