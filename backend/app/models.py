from datetime import UTC, datetime
from enum import StrEnum

from datetime import date as date_
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Double,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    # Stored as naive UTC; converted to the company timezone for display/reports.
    return datetime.now(UTC).replace(tzinfo=None)


class Role(StrEnum):
    ADMIN = "admin"
    EMPLOYEE = "employee"


class EventType(StrEnum):
    IN = "IN"
    OUT = "OUT"


class EventStatus(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"  # face did not match; kept for admin review


class RejectReason(StrEnum):
    NO_MATCH = "no_match"  # face is not the employee's
    AMBIGUOUS = "ambiguous"  # another employee's face is (almost) as close: look-alike
    LIVENESS = "liveness"  # blink/smile not seen on the server, or frames of another person
    REPLAY = "replay"  # same photo / near-identical face encoding as an earlier photo


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Assigned by the server: EMP001, EMP002, ...
    emp_code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    # 10-digit mobile; the login ID. Optional for staff without a phone.
    mobile: Mapped[str | None] = mapped_column(String(15), unique=True, nullable=True)
    role: Mapped[str] = mapped_column(String(16), default=Role.EMPLOYEE)
    # NULL for staff without a phone: they never log in, they use a shared phone.
    password_hash: Mapped[str | None] = mapped_column(String(100), nullable=True)
    has_phone: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped on password change / deactivation: every token issued before is invalid.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Google Authenticator (admins only, see core/totp.py). The pending secret is the
    # one being set up, until the admin confirms it with a first code.
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_pending_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Time step of the last accepted code: a code can't be used twice.
    # Salary changes need no new code until this time, from this phone only.
    totp_verified_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    totp_verified_device: Mapped[int | None] = mapped_column(Integer, nullable=True)
    totp_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    encodings: Mapped[list["FaceEncoding"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    devices: Mapped[list["Device"]] = relationship(back_populates="owner")


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    # The employee this phone is registered to: the only one who can clock in on it.
    # None: a phone someone logged in on without registering it (they already have a
    # registered phone); it can be used to view attendance, not to clock in.
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True,
                                                      nullable=True)
    model: Mapped[str] = mapped_column(String(120), default="")
    # Shared phones may clock in staff who have no phone of their own.
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False)
    registered_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    owner: Mapped[User | None] = relationship(back_populates="devices")


class FaceEncoding(Base):
    __tablename__ = "face_encodings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # 128 floats from face_recognition.face_encodings()
    encoding: Mapped[list[float]] = mapped_column(JSON)
    photo_path: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped[User] = relationship(back_populates="encodings")


class AttendanceEvent(Base):
    __tablename__ = "attendance_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # Who was logged in on the phone (differs from user_id on a shared phone).
    clocked_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # Kept as a plain id (not FK) so resetting a device never deletes history.
    device_pk: Mapped[int | None] = mapped_column(Integer, nullable=True)
    device_owner_name: Mapped[str] = mapped_column(String(120), default="")
    type: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(16), default=EventStatus.ACCEPTED)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    distance: Mapped[float | None] = mapped_column(Float, nullable=True)
    liveness: Mapped[str] = mapped_column(String(16), default="")  # "blink" / "smile"
    # Why a rejected attempt was rejected (RejectReason); "" when accepted.
    reason: Mapped[str] = mapped_column(String(32), default="", server_default="")
    selfie_path: Mapped[str] = mapped_column(String(255), default="")
    # Kept to detect replays of earlier selfies (same file or near-identical face).
    encoding: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    image_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Phase 2 (geo-fencing): collected from day one.
    lat: Mapped[float | None] = mapped_column(Double, nullable=True)
    lng: Mapped[float | None] = mapped_column(Double, nullable=True)
    accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    clocked_by: Mapped[User] = relationship(foreign_keys=[clocked_by_id])


class LivenessChallenge(Base):
    """One-time blink/smile challenge chosen by the server before each clock attempt."""

    __tablename__ = "liveness_challenges"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # random, unguessable
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # who clocks in
    issued_to_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # logged in
    device_pk: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))  # "blink" / "smile"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ClockSettings(Base):
    """Company-wide clock-in rules, one row (id 1), changed by admins in the app."""

    __tablename__ = "clock_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Ask for a blink or smile on camera before accepting the face. Off: the face match
    # alone decides (staff found the actions annoying); a held-up photo can then pass.
    liveness_required: Mapped[bool] = mapped_column(Boolean, default=False,
                                                    server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class Office(Base):
    """A place staff may clock in from (geo-fence). With no active office, clock-in
    works anywhere; with one or more, only within an office's radius."""

    __tablename__ = "offices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    lat: Mapped[float] = mapped_column(Double)
    lng: Mapped[float] = mapped_column(Double)
    radius_m: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LoginFailure(Base):
    """Failed logins, for rate limiting by mobile number and by client IP."""

    __tablename__ = "login_failures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), index=True)  # "m:<mobile>" / "ip:<address>"
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


# ============================ salary ============================
# Money: Numeric (exact decimal), never float. Rates keep 3 decimals (45.875),
# amounts 2. Hours keep 2 decimals.
RATE = Numeric(12, 3)
MONEY = Numeric(12, 2)
HOURS = Numeric(8, 2)


class SalaryConfig(Base):
    """Current salary terms of one employee. Every change is copied to
    SalaryConfigHistory first, and finalized slips keep their own snapshot."""

    __tablename__ = "salary_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    daily_wage: Mapped[Decimal] = mapped_column(RATE)  # per shift (shift_hours long)
    # Hours that make one shift for this employee; worked time above it is overtime.
    shift_hours: Mapped[Decimal] = mapped_column(HOURS, default=Decimal("8"),
                                                 server_default="8.00")
    transport: Mapped[Decimal] = mapped_column(MONEY)  # per month
    ot_rate: Mapped[Decimal] = mapped_column(RATE)  # per overtime hour
    sunday_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("200"))
    holiday_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("200"))
    sunday_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    holiday_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    user: Mapped[User] = relationship(foreign_keys=[user_id])


class SalaryConfigHistory(Base):
    """Every version of an employee's salary terms (rate snapshots)."""

    __tablename__ = "salary_config_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    values: Mapped[dict] = mapped_column(JSON)  # all config fields as strings
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    changed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str] = mapped_column(String(120), default="")


class Holiday(Base):
    """National holidays (admin-managed calendar)."""

    __tablename__ = "holidays"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[date_] = mapped_column(Date, unique=True)
    name: Mapped[str] = mapped_column(String(80))


class WorkDay(Base):
    """Hours, shift and overtime of one employee on one working day, derived from the
    original clock events (which are never modified). A shift belongs to the day of
    its clock-in, so overnight work counts on the day it started."""

    __tablename__ = "work_days"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_work_days_user_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    day: Mapped[date_] = mapped_column(Date, index=True)
    first_in: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # UTC
    last_out: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # UTC
    worked_hours: Mapped[Decimal] = mapped_column(HOURS, default=Decimal("0"))
    shifts: Mapped[int] = mapped_column(Integer, default=0)  # 0 or 1
    overtime_hours: Mapped[Decimal] = mapped_column(HOURS, default=Decimal("0"))
    is_sunday: Mapped[bool] = mapped_column(Boolean, default=False)
    is_holiday: Mapped[bool] = mapped_column(Boolean, default=False)
    missing_out: Mapped[bool] = mapped_column(Boolean, default=False)  # IN never closed
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MonthlyAttendance(Base):
    """Monthly totals of WorkDay rows for one employee."""

    __tablename__ = "monthly_attendance"
    __table_args__ = (
        UniqueConstraint("user_id", "year", "month", name="uq_monthly_attendance"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    days_worked: Mapped[int] = mapped_column(Integer, default=0)
    shifts: Mapped[int] = mapped_column(Integer, default=0)
    total_hours: Mapped[Decimal] = mapped_column(HOURS, default=Decimal("0"))
    overtime_hours: Mapped[Decimal] = mapped_column(HOURS, default=Decimal("0"))
    sundays_worked: Mapped[int] = mapped_column(Integer, default=0)
    holidays_worked: Mapped[int] = mapped_column(Integer, default=0)
    missing_out_days: Mapped[int] = mapped_column(Integer, default=0)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SalarySlip(Base):
    """A month's salary for one employee: draft (editable) or finalized (frozen).

    lines: [{key, quantity, rate, amount, auto_quantity, auto_rate, auto_amount}] as
    decimal strings. A finalized slip also freezes the config and attendance it was
    computed from, so later rate changes never alter it."""

    __tablename__ = "salary_slips"
    __table_args__ = (UniqueConstraint("user_id", "year", "month", name="uq_salary_slip"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft / finalized
    lines: Mapped[list] = mapped_column(JSON)
    total: Mapped[Decimal] = mapped_column(MONEY)
    amount_in_words: Mapped[str] = mapped_column(Text)
    config_snapshot: Mapped[dict] = mapped_column(JSON)
    attendance_snapshot: Mapped[dict] = mapped_column(JSON)
    slip_date: Mapped[date_ | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finalized_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class SalaryAdjustment(Base):
    """Audit trail: every value an admin changed on a slip (old -> new)."""

    __tablename__ = "salary_adjustments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slip_id: Mapped[int] = mapped_column(ForeignKey("salary_slips.id"), index=True)
    line_key: Mapped[str] = mapped_column(String(20))
    field: Mapped[str] = mapped_column(String(20))  # quantity / rate / amount
    old_value: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_value: Mapped[str | None] = mapped_column(String(32), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    changed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
