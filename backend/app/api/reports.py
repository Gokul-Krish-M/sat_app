import calendar
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core import totp
from app.core.locks import named_lock
from app.core.security import Session_, require_admin
from app.db import get_db
from app.services import attendance_csv as sheet_csv
from app.services.salary import check_month

router = APIRouter(prefix="/admin/reports", tags=["reports"], dependencies=[Depends(require_admin)])


@router.get("/attendance.csv")
def attendance_csv(
    year: int = Query(),
    month: int = Query(),
    db: Session = Depends(get_db),
):
    """One month in the register layout (see services/attendance_csv.py)."""
    check_month(year, month)
    filename = f"attendance_{calendar.month_name[month]}_{year}.csv"
    return StreamingResponse(
        iter([sheet_csv.month_csv(db, year, month)]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class IssueOut(BaseModel):
    """A day that can be fixed in the app: the file's cells and what is wrong."""
    day: int
    in_time: str
    out_time: str
    diff: str
    message: str


class ImportRowOut(BaseModel):
    index: int  # row number among the employees in the file, for fixes
    name: str
    # matched: an employee / new: will be added (no phone) / not_found / ambiguous /
    # duplicate (the employee is in an earlier row too). Only matched and new are imported.
    status: str
    emp_code: str | None
    days: int
    hours: str
    shifts: int
    overtime: str
    warnings: list[str]
    issues: list[IssueOut]
    fixed: list[int]  # days whose times were typed in the app


class ImportOut(BaseModel):
    year: int
    month: int
    applied: bool
    rows: list[ImportRowOut]
    warnings: list[str]
    days: int  # days that will be (or were) imported, all employees


@router.post("/attendance-import", response_model=ImportOut)
def attendance_import(
    file: UploadFile = File(...),
    year: int = Form(),
    month: int = Form(),
    apply: bool = Form(False),
    create_missing: bool = Form(False),
    fixes: str = Form("[]"),
    code: totp.TotpCode = None,
    sess: Session_ = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Import a month of attendance from the register CSV.

    apply=false (default) only previews: nothing is written and no authenticator code
    is needed. apply=true replaces this month's earlier imported clock events of every
    employee in the file. Days with app check-ins and days from today on are skipped.
    """
    check_month(year, month)
    if apply:
        totp.enforce(db, sess.user, code, grace_device=sess.device.id)  # changes pay
    data = file.file.read(sheet_csv.MAX_IMPORT_BYTES + 1)
    try:
        sheet = sheet_csv.parse_sheet(data, year, month, _parse_fixes(fixes))
    except sheet_csv.SheetError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e

    with named_lock(db, "attendance-import"):
        results = sheet_csv.plan(db, sheet, year, month, create_missing)
        if apply:
            sheet_csv.apply(db, results, year, month, sess.user)
        db.commit()  # also stores the used authenticator code
    return ImportOut(
        year=year,
        month=month,
        applied=apply,
        warnings=sheet.warnings,
        days=sum(r.days for r in results if r.status in ("matched", "new")),
        rows=[
            ImportRowOut(
                index=r.index, name=r.name, status=r.status, emp_code=r.emp_code, days=r.days,
                hours=f"{r.hours:.2f}", shifts=r.shifts, overtime=f"{r.overtime:.2f}",
                warnings=r.warnings, fixed=r.fixed,
                issues=[IssueOut(day=i.day, in_time=i.in_raw, out_time=i.out_raw,
                                 diff=i.diff_raw, message=i.message) for i in r.issues],
            )
            for r in results
        ],
    )


MAX_FIXES = 2000


def _parse_fixes(raw: str) -> sheet_csv.Fixes:
    """fixes: JSON [{"row": 0, "day": 19, "in": "7:00 pm", "out": "7:00 am"}, ...]"""
    bad = HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid fixes")
    try:
        items = json.loads(raw)
    except ValueError as e:
        raise bad from e
    if not isinstance(items, list) or len(items) > MAX_FIXES:
        raise bad
    out: sheet_csv.Fixes = {}
    for f in items:
        if not isinstance(f, dict):
            raise bad
        row, day, tin, tout = f.get("row"), f.get("day"), f.get("in", ""), f.get("out", "")
        if (not isinstance(row, int) or not isinstance(day, int) or not 0 <= row < 10000
                or not 1 <= day <= 31 or not isinstance(tin, str) or not isinstance(tout, str)
                or len(tin) > 20 or len(tout) > 20):
            raise bad
        out[(row, day)] = (tin, tout)
    return out
