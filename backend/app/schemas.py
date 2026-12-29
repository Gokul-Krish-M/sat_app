from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


MIN_PASSWORD_LEN = 8


class LoginIn(BaseModel):
    mobile: str = Field(max_length=32)
    password: str = Field(max_length=128)
    device_id: str = Field(min_length=4, max_length=128)
    device_model: str = Field(default="", max_length=120)
    # Admins: the current Google Authenticator code (every login).
    totp_code: str | None = Field(default=None, max_length=16)


class DeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    # The raw device id / OS string stay server-side; they are never shown to anyone.
    id: int
    is_shared: bool
    owner_user_id: int | None  # None: not registered to anyone (view-only phone)
    owner_name: str = ""
    owner_emp_code: str = ""
    owner_is_admin: bool = False
    registered_at: datetime


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    emp_code: str
    name: str
    mobile: str | None
    role: str
    has_phone: bool
    active: bool
    enrolled: bool = False
    has_password: bool = False
    # Google Authenticator linked (admins): needed for salary and admin changes.
    totp_enabled: bool = False


class TotpSetupIn(BaseModel):
    password: str = Field(max_length=128)
    # Required only when replacing an already linked authenticator.
    code: str | None = Field(default=None, max_length=16)


class TotpSetupOut(BaseModel):
    secret: str  # for typing into the authenticator by hand
    otpauth_uri: str  # for the QR code


class TotpCodeIn(BaseModel):
    code: str = Field(max_length=16)


class LoginOut(BaseModel):
    token: str
    user: UserOut
    device: DeviceOut
    # This phone is registered to the user: clock-in/out works here. False: the user
    # can view their attendance, but clocks in on their own phone (see clock_note).
    can_clock: bool = True
    clock_note: str = ""


class EmployeeCreate(BaseModel):
    # emp_code is not accepted: the server assigns EMP001, EMP002, ...
    name: str = Field(min_length=1, max_length=120)
    # Required when has_phone is true (it is the login ID).
    mobile: str | None = None
    has_phone: bool = True
    # Required when has_phone is true.
    password: str | None = Field(default=None, min_length=MIN_PASSWORD_LEN, max_length=128)
    role: str = "employee"


class EmployeeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    mobile: str | None = None
    has_phone: bool | None = None
    password: str | None = Field(default=None, min_length=MIN_PASSWORD_LEN, max_length=128)
    active: bool | None = None


class EmployeeRestore(BaseModel):
    """Bring back a removed employee. Their old mobile and password are kept unless
    replaced here (needed when someone else took the number in the meantime)."""
    mobile: str | None = None
    password: str | None = Field(default=None, min_length=MIN_PASSWORD_LEN, max_length=128)


class DeviceUpdate(BaseModel):
    is_shared: bool


class ChallengeIn(BaseModel):
    # Set on a shared phone when clocking in someone else.
    for_user_id: int | None = None


class ChallengeOut(BaseModel):
    challenge_id: str
    action: str  # "blink" / "smile": what the person must do on camera; "none": nothing
    frames_required: int  # live frames to send with the final photo
    expires_at: datetime
    # Offices are set up: the phone must send its location, from inside an office.
    location_required: bool = False


class ClockStatusOut(BaseModel):
    """Is the employee clocked in now? next_type: the action the clock button does."""
    clocked_in: bool
    next_type: str  # IN / OUT
    since: datetime | None  # local time of the open IN (clocked in) or the last OUT


class ClockResult(BaseModel):
    accepted: bool
    type: str | None = None  # IN / OUT when accepted
    ts: datetime | None = None  # local time
    employee_name: str
    message: str


class EventOut(BaseModel):
    id: int
    type: str
    status: str
    ts: datetime  # local time
    distance: float | None
    liveness: str
    device_owner_name: str
    clocked_by_name: str
    selfie_url: str | None
    reason: str = ""  # why a rejected attempt was rejected


class DayRowOut(BaseModel):
    user_id: int
    emp_code: str
    name: str
    has_phone: bool
    in_time: datetime | None
    out_time: datetime | None
    hours: float | None
    regular_hours: float | None = None
    overtime_hours: float | None = None
    status: str
    in_device_owner: str
    out_device_owner: str
    in_via_other_phone: bool
    out_via_other_phone: bool
    photo_url: str | None


class DaySummaryOut(BaseModel):
    date: date
    present: int
    absent: int
    still_in: int
    total_hours: float = 0.0
    overtime_hours: float = 0.0
    rows: list[DayRowOut]


class HistoryDayOut(BaseModel):
    """One day of one employee's attendance."""

    date: date
    status: str  # present / absent / still_in
    in_time: datetime | None  # first IN, local time
    out_time: datetime | None  # last OUT, local time
    hours: float | None  # total worked
    regular_hours: float | None
    overtime_hours: float | None


class HistoryOut(BaseModel):
    user_id: int
    emp_code: str
    name: str
    from_date: date
    to_date: date
    regular_hours_per_day: float
    days_present: int  # present + still_in
    days_absent: int
    total_hours: float
    regular_hours: float
    overtime_hours: float
    days: list[HistoryDayOut]  # newest first
