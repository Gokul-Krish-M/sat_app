from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder secrets shipped in code / .env.example. A server must never run with them:
# anyone who reads the repository could forge an admin token.
_KNOWN_WEAK_SECRETS = {"dev-secret-change-me", "replace-with-a-long-random-string"}
MIN_JWT_SECRET_LEN = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "mysql+pymysql://attendance:change-me@localhost:3306/attendance"
    # No usable default on purpose: the app refuses to start without a strong secret.
    jwt_secret: str = ""
    jwt_expire_hours: int = 24 * 30
    media_dir: Path = Path("media")
    timezone: str = "Asia/Kolkata"
    # A clock-out more than this many hours after the clock-in does not close that shift
    # (forgotten clock-out); within it, an OUT after midnight closes an overnight shift.
    max_shift_hours: int = 20
    # Hours per day counted as regular time; anything above is overtime.
    regular_hours_per_day: float = 8.0
    # Ignore a second clock attempt within this many seconds (double taps).
    clock_cooldown_seconds: int = 60
    # Expose /docs and /openapi.json (handy in development, off in production).
    enable_docs: bool = False

    # ---- face matching (face_recognition / dlib distances; lower = more similar) ----
    # Max distance between the clock-in photo and the employee's enrolled face.
    face_tolerance: float = 0.5
    # Another employee must be at least this much further away than the target,
    # otherwise the match is ambiguous (look-alikes, duplicate enrollments) and is rejected.
    face_ambiguity_margin: float = 0.08
    # Below this distance a "new" photo is a copy of an enrolled / earlier photo (replay).
    face_replay_distance: float = 0.08
    # Liveness frames must show the same person as the final photo.
    face_frame_tolerance: float = 0.6
    # Enrollment: all photos must be of one person (max pairwise distance).
    enroll_consistency_tolerance: float = 0.6
    # Enrollment: the face is a duplicate of an existing employee when the median distance
    # of the new photos to that employee is at or below this. Kept equal to face_tolerance:
    # a face further away than that could never clock in as the other employee anyway.
    # (0.6, dlib's loose "maybe the same person" limit, flagged different people as
    # duplicates; separate photos of one person measure ~0.2-0.45.)
    duplicate_face_tolerance: float = 0.5
    # ...or when any single new photo is at least this close (one photo this close is
    # the same person even if the other photos are at an odd angle).
    duplicate_face_hard_tolerance: float = 0.4

    # ---- image quality ----
    min_face_px_clock: int = 90
    min_face_px_enroll: int = 110
    min_brightness: float = 40.0
    max_brightness: float = 225.0
    min_sharpness: float = 12.0

    # ---- liveness (dlib 68-point landmarks) ----
    liveness_challenge_seconds: int = 90
    # Blink: closed-eye frame EAR must be <= this fraction of the open-eye EAR...
    blink_closed_ratio: float = 0.75
    # ...and the open-eye EAR must be at least this (eyes really open). Measured on real
    # phone captures: narrow eyes / phone held low give ~0.15-0.2 with eyes open.
    blink_open_min_ear: float = 0.14
    # Smile: mouth width / eye distance must grow by at least this factor.
    smile_min_growth: float = 1.08

    # ---- abuse limits ----
    face_fail_limit: int = 5  # wrong-face / replay attempts for one employee...
    liveness_fail_limit: int = 10  # blink/smile not clear (face matched): separate limit
    face_fail_window_minutes: int = 15  # ...within this window lock that employee out
    clocker_fail_limit: int = 10  # rejected attempts made from one account (shared phone)
    challenge_limit: int = 10  # liveness challenges per account...
    challenge_window_minutes: int = 5  # ...per window
    login_fail_limit_mobile: int = 5
    login_fail_limit_ip: int = 20
    login_fail_window_minutes: int = 15
    # After a correct Google Authenticator code, salary changes from the same phone need
    # no new code for this long (0: ask every time).
    totp_grace_minutes: int = 15
    # Name shown above the code in Google Authenticator (set before admins link it:
    # already linked phones keep the old name until relinked).
    totp_issuer: str = "SAT Clock-in"
    # Printed at the top of downloaded salary slips (PDF). Empty: no company line.
    company_name: str = ""

    @model_validator(mode="after")
    def _check_secret(self) -> "Settings":
        if self.jwt_secret in _KNOWN_WEAK_SECRETS or len(self.jwt_secret) < MIN_JWT_SECRET_LEN:
            raise ValueError(
                f"JWT_SECRET must be set in .env to a random string of at least "
                f"{MIN_JWT_SECRET_LEN} characters (and not the example value). Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
