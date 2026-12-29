"""Salary calculator (admin only).

Original clock events are never changed here. Day/month figures are recomputed from
them into work_days / monthly_attendance; admin edits live only on the salary slip
(with an audit trail); a finalized slip freezes its rates and attendance.
"""

import calendar
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import totp
from app.core.config import get_settings
from app.core.locks import named_lock
from app.core.security import Session_, require_admin
from app.db import get_db
from app.models import (
    Holiday,
    Role,
    SalaryAdjustment,
    SalaryConfig,
    SalaryConfigHistory,
    SalarySlip,
    User,
    utcnow,
)
from app.services import payslip_pdf
from app.services import salary as sal
from app.services.attendance import local_today, to_local

router = APIRouter(prefix="/admin/salary", tags=["salary"], dependencies=[Depends(require_admin)])


# ---------------------------------------------------------------- schemas


class ConfigIn(BaseModel):
    daily_wage: Any
    transport: Any
    ot_rate: Any
    shift_hours: Any = "8"
    sunday_rate: Any = "200"
    holiday_rate: Any = "200"
    sunday_eligible: bool = True
    holiday_eligible: bool = True


class ConfigOut(BaseModel):
    daily_wage: str
    shift_hours: str
    transport: str
    ot_rate: str
    sunday_rate: str
    holiday_rate: str
    sunday_eligible: bool
    holiday_eligible: bool


class EmployeeSalaryOut(BaseModel):
    user_id: int
    emp_code: str
    name: str
    active: bool
    config: ConfigOut


class ConfigHistoryOut(BaseModel):
    changed_at: Any
    changed_by: str
    note: str
    values: dict


class HolidayIn(BaseModel):
    day: date
    name: str = Field(min_length=1, max_length=80)


class HolidayOut(BaseModel):
    id: int
    day: date
    name: str


class OverridesIn(BaseModel):
    # {"days": {"quantity": "25", "rate": "830"}, "transport": {"amount": "2000"}, ...}
    overrides: dict = Field(default_factory=dict)


class WorkDayOut(BaseModel):
    day: date
    first_in: Any
    last_out: Any
    worked_hours: str
    shifts: int
    overtime_hours: str
    is_sunday: bool
    is_holiday: bool
    holiday_name: str = ""
    missing_out: bool


class SlipOut(BaseModel):
    user_id: int
    emp_code: str
    name: str
    year: int
    month: int
    status: str  # new / draft / finalized
    slip_date: date
    lines: list[dict]
    total: str
    amount_in_words: str
    config: dict
    summary: dict
    days: list[WorkDayOut]
    warnings: list[str]
    finalized_at: Any = None


# ---------------------------------------------------------------- rates


def _employee(db: Session, user_id: int) -> User:
    u = db.get(User, user_id)
    if not u or u.role != Role.EMPLOYEE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    return u


def _config(db: Session, user_id: int) -> SalaryConfig:
    c = db.scalar(select(SalaryConfig).where(SalaryConfig.user_id == user_id))
    if not c:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No salary rates set for this employee")
    return c


@router.get("/employees", response_model=list[EmployeeSalaryOut])
def salary_employees(db: Session = Depends(get_db)):
    """Employees on the payroll (those with salary rates), by name."""
    rows = db.execute(
        select(SalaryConfig, User).join(User, User.id == SalaryConfig.user_id).order_by(User.name)
    ).all()
    return [
        EmployeeSalaryOut(user_id=u.id, emp_code=u.emp_code, name=u.name, active=u.active,
                          config=ConfigOut(**sal.config_values(c)))
        for c, u in rows
    ]


@router.put("/employees/{user_id}/config", response_model=ConfigOut)
def set_config(
    user_id: int,
    body: ConfigIn,
    code: totp.TotpCode = None,
    sess: Session_ = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Change one employee's rates (or put them on the payroll: the first rates).
    Other employees and finalized slips are unaffected; the new version is recorded
    in the rate history. Needs a Google Authenticator code."""
    totp.enforce(db, sess.user, code, grace_device=sess.device.id)
    _employee(db, user_id)
    values = {
        "daily_wage": sal.parse_value(body.daily_wage, 3, sal.MAX_RATE, "Daily wage"),
        "shift_hours": sal.parse_value(body.shift_hours, 2, sal.MAX_SHIFT_HOURS, "Shift hours"),
        "transport": sal.parse_value(body.transport, 2, sal.MAX_TRANSPORT, "Transport"),
        "ot_rate": sal.parse_value(body.ot_rate, 3, sal.MAX_RATE, "OT rate"),
        "sunday_rate": sal.parse_value(body.sunday_rate, 3, sal.MAX_RATE, "Sunday rate"),
        "holiday_rate": sal.parse_value(body.holiday_rate, 3, sal.MAX_RATE, "Holiday rate"),
        "sunday_eligible": body.sunday_eligible,
        "holiday_eligible": body.holiday_eligible,
    }
    if values["shift_hours"] < sal.MIN_SHIFT_HOURS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Shift hours: at least {sal.MIN_SHIFT_HOURS}")
    c = db.scalar(select(SalaryConfig).where(SalaryConfig.user_id == user_id))
    if c is None:
        c = SalaryConfig(user_id=user_id)
        db.add(c)
    for k, v in values.items():
        setattr(c, k, v)
    c.updated_at = utcnow()
    c.updated_by_id = sess.user.id
    db.flush()
    db.add(SalaryConfigHistory(user_id=user_id, values=sal.config_values(c),
                               changed_by_id=sess.user.id, note="edited by admin"))
    db.commit()
    return ConfigOut(**sal.config_values(c))


@router.get("/employees/{user_id}/config/history", response_model=list[ConfigHistoryOut])
def config_history(user_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(select(SalaryConfigHistory).where(SalaryConfigHistory.user_id == user_id)
                      .order_by(SalaryConfigHistory.id.desc()))
    out = []
    for h in rows:
        by = db.get(User, h.changed_by_id) if h.changed_by_id else None
        out.append(ConfigHistoryOut(changed_at=to_local(h.changed_at),
                                    changed_by=by.name if by else "system",
                                    note=h.note, values=h.values))
    return out


# ---------------------------------------------------------------- holidays


@router.get("/holidays", response_model=list[HolidayOut])
def list_holidays(year: int | None = None, db: Session = Depends(get_db)):
    q = select(Holiday).order_by(Holiday.day)
    if year:
        q = q.where(Holiday.day >= date(year, 1, 1), Holiday.day <= date(year, 12, 31))
    return [HolidayOut(id=h.id, day=h.day, name=h.name) for h in db.scalars(q)]


@router.post("/holidays", response_model=HolidayOut, status_code=201)
def add_holiday(body: HolidayIn, code: totp.TotpCode = None,
                sess: Session_ = Depends(require_admin), db: Session = Depends(get_db)):
    totp.enforce(db, sess.user, code, grace_device=sess.device.id)
    if db.scalar(select(Holiday).where(Holiday.day == body.day)):
        raise HTTPException(status.HTTP_409_CONFLICT, "A holiday is already set on that date")
    h = Holiday(day=body.day, name=body.name.strip())
    db.add(h)
    db.commit()
    return HolidayOut(id=h.id, day=h.day, name=h.name)


@router.delete("/holidays/{holiday_id}", status_code=204)
def delete_holiday(holiday_id: int, code: totp.TotpCode = None,
                   sess: Session_ = Depends(require_admin), db: Session = Depends(get_db)):
    totp.enforce(db, sess.user, code, grace_device=sess.device.id)
    h = db.get(Holiday, holiday_id)
    if not h:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Holiday not found")
    db.delete(h)
    db.commit()


# ---------------------------------------------------------------- slips


def _slip(db: Session, user_id: int, year: int, month: int) -> SalarySlip | None:
    return db.scalar(select(SalarySlip).where(
        SalarySlip.user_id == user_id, SalarySlip.year == year, SalarySlip.month == month))


def _days_out(db: Session, days, first: date, last: date) -> list[WorkDayOut]:
    names = sal.holidays_between(db, first, last)
    return [
        WorkDayOut(
            day=d.day,
            first_in=to_local(d.first_in) if d.first_in else None,
            last_out=to_local(d.last_out) if d.last_out else None,
            worked_hours=str(d.worked_hours), shifts=d.shifts,
            overtime_hours=str(d.overtime_hours), is_sunday=d.is_sunday,
            is_holiday=d.is_holiday, holiday_name=names.get(d.day, ""),
            missing_out=d.missing_out,
        )
        for d in days
    ]


def _warnings(summary: dict, cfg: dict) -> list[str]:
    w = []
    if summary["missing_out_days"]:
        w.append(f"{summary['missing_out_days']} day(s) without a clock-out: those hours are "
                 "not counted. Check the attendance, or adjust the quantities.")
    if not cfg["sunday_eligible"]:
        w.append("Not eligible for Sunday pay.")
    if not cfg["holiday_eligible"]:
        w.append("Not eligible for national holiday pay.")
    return w


def _build(db: Session, user: User, year: int, month: int, overrides_raw: dict | None,
           use_saved_overrides: bool) -> tuple[SlipOut, sal.Calculation, dict, dict, dict]:
    """Current (not finalized) slip: fresh attendance + current rates + edits."""
    sal.check_month(year, month)
    cfg = sal.config_values(_config(db, user.id))
    data = sal.refresh_month(db, user, year, month)
    summary = sal.summary_values(data.summary)
    slip = _slip(db, user.id, year, month)
    if overrides_raw is None and use_saved_overrides and slip is not None:
        overrides_raw = {ln["key"]: {f: ln["amount" if f == "amount" else f] for f in ln["edited"]}
                         for ln in slip.lines if ln["edited"]}
    overrides = sal.normalize_overrides(overrides_raw)
    calc = sal.calculate(cfg, summary, overrides)
    first, last = sal.month_range(year, month)
    out = SlipOut(
        user_id=user.id, emp_code=user.emp_code, name=user.name, year=year, month=month,
        status=slip.status if slip else "new",
        slip_date=local_today(), lines=calc.lines, total=str(calc.total),
        amount_in_words=calc.words, config=cfg, summary=summary,
        days=_days_out(db, data.days, first, last), warnings=_warnings(summary, cfg),
    )
    return out, calc, cfg, summary, overrides


def _finalized_out(db: Session, user: User, slip: SalarySlip) -> SlipOut:
    first, last = sal.month_range(slip.year, slip.month)
    snap = slip.attendance_snapshot
    return SlipOut(
        user_id=user.id, emp_code=user.emp_code, name=user.name, year=slip.year,
        month=slip.month, status="finalized", slip_date=slip.slip_date, lines=slip.lines,
        total=str(slip.total), amount_in_words=slip.amount_in_words,
        config=slip.config_snapshot, summary=snap["summary"],
        days=[WorkDayOut(**d) for d in snap["days"]],
        warnings=_warnings(snap["summary"], slip.config_snapshot),
        finalized_at=to_local(slip.finalized_at) if slip.finalized_at else None,
    )


@router.get("/{user_id}/{year}/{month}", response_model=SlipOut)
def get_slip(user_id: int, year: int, month: int, db: Session = Depends(get_db)):
    """The month's salary slip: finalized (frozen), or calculated from attendance with
    any saved draft edits applied."""
    user = _employee(db, user_id)
    slip = _slip(db, user_id, year, month)
    if slip and slip.status == "finalized":
        return _finalized_out(db, user, slip)
    return _build(db, user, year, month, None, use_saved_overrides=True)[0]


@router.get("/{user_id}/{year}/{month}/pdf", response_class=Response)
def slip_pdf(user_id: int, year: int, month: int, db: Session = Depends(get_db)):
    """Download a finalized salary slip as a PDF, with everything the slip screen shows.
    Drafts can't be downloaded: their figures may still change."""
    user = _employee(db, user_id)
    slip = _slip(db, user_id, year, month)
    if not slip or slip.status != "finalized":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Finalize the salary slip before downloading it")
    out = _finalized_out(db, user, slip)
    data = payslip_pdf.render(out, company_name=get_settings().company_name.strip(),
                              generated_at=to_local(utcnow()))
    filename = f"salary_slip_{user.emp_code}_{calendar.month_name[month]}_{year}.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/{user_id}/{year}/{month}/calculate", response_model=SlipOut)
def calculate_slip(user_id: int, year: int, month: int, body: OverridesIn = Body(...),
                   db: Session = Depends(get_db)):
    """Recalculate with the given edits (validated) without saving."""
    user = _employee(db, user_id)
    _not_finalized(db, user_id, year, month)
    return _build(db, user, year, month, body.overrides, use_saved_overrides=False)[0]


@router.put("/{user_id}/{year}/{month}", response_model=SlipOut)
def save_draft(user_id: int, year: int, month: int, body: OverridesIn = Body(...),
               code: totp.TotpCode = None,
               sess: Session_ = Depends(require_admin), db: Session = Depends(get_db)):
    totp.enforce(db, sess.user, code, grace_device=sess.device.id)
    return _save(db, sess, user_id, year, month, body.overrides, finalize=False)


@router.post("/{user_id}/{year}/{month}/finalize", response_model=SlipOut)
def finalize(user_id: int, year: int, month: int, body: OverridesIn = Body(...),
             code: totp.TotpCode = None,
             sess: Session_ = Depends(require_admin), db: Session = Depends(get_db)):
    """Save and lock the slip: rates and attendance are frozen into it, so later rate
    or attendance changes never alter a finalized salary."""
    totp.enforce(db, sess.user, code, grace_device=sess.device.id)
    return _save(db, sess, user_id, year, month, body.overrides, finalize=True)


def _not_finalized(db: Session, user_id: int, year: int, month: int) -> None:
    s = _slip(db, user_id, year, month)
    if s and s.status == "finalized":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "This salary slip is finalized and can no longer be changed")


def _save(db: Session, sess: Session_, user_id: int, year: int, month: int,
          overrides_raw: dict, finalize: bool) -> SlipOut:
    user = _employee(db, user_id)
    with named_lock(db, f"slip:{user_id}:{year}:{month}"):
        _not_finalized(db, user_id, year, month)
        out, calc, cfg, summary, _ = _build(db, user, year, month, overrides_raw,
                                            use_saved_overrides=False)
        slip = _slip(db, user_id, year, month)
        previous = {ln["key"]: ln for ln in slip.lines} if slip else {}
        if slip is None:
            slip = SalarySlip(user_id=user_id, year=year, month=month)
            db.add(slip)
        slip.lines = calc.lines
        slip.total = calc.total
        slip.amount_in_words = calc.words
        slip.config_snapshot = cfg
        slip.attendance_snapshot = {
            "summary": summary,
            "days": [d.model_dump(mode="json") for d in out.days],
        }
        slip.updated_at = utcnow()
        slip.updated_by_id = sess.user.id
        if finalize:
            slip.status = "finalized"
            slip.slip_date = local_today()
            slip.finalized_at = utcnow()
            slip.finalized_by_id = sess.user.id
        else:
            slip.status = "draft"
        db.flush()
        # Audit: every value that differs from what was there before.
        for ln in calc.lines:
            before = previous.get(ln["key"])
            for field in ("quantity", "rate", "amount"):
                old = before[field] if before else ln[f"auto_{field}"]
                new = ln[field]
                if new is not None and old is not None and Decimal(old) != Decimal(new):
                    db.add(SalaryAdjustment(slip_id=slip.id, line_key=ln["key"], field=field,
                                            old_value=old, new_value=new,
                                            changed_by_id=sess.user.id))
        db.commit()
    if finalize:
        return _finalized_out(db, user, slip)
    out.status = "draft"
    return out


@router.get("/{user_id}/{year}/{month}/adjustments")
def adjustments(user_id: int, year: int, month: int, db: Session = Depends(get_db)):
    slip = _slip(db, user_id, year, month)
    if not slip:
        return []
    rows = db.scalars(select(SalaryAdjustment).where(SalaryAdjustment.slip_id == slip.id)
                      .order_by(SalaryAdjustment.id))
    out = []
    for a in rows:
        by = db.get(User, a.changed_by_id) if a.changed_by_id else None
        out.append({"line": a.line_key, "field": a.field, "old": a.old_value,
                    "new": a.new_value, "changed_at": to_local(a.changed_at),
                    "changed_by": by.name if by else ""})
    return out
