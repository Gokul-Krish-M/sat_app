import hashlib
import logging
import secrets
from datetime import date, timedelta

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import history_out, history_range, user_out
from app.core.config import get_settings
from app.core.locks import named_lock
from app.core.security import Session_, current_session, owns_device
from app.db import get_db
from app.face import engine, liveness
from app.models import (
    AttendanceEvent,
    EventStatus,
    EventType,
    LivenessChallenge,
    RejectReason,
    Role,
    User,
    utcnow,
)
from app.schemas import (
    ChallengeIn,
    ChallengeOut,
    ClockResult,
    ClockStatusOut,
    EventOut,
    HistoryOut,
    UserOut,
)
from app.services import clock_rules, faces, media
from app.services.attendance import accepted_events, local_today, next_event_type, to_local

router = APIRouter(prefix="/attendance", tags=["attendance"])

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_FRAMES = max(liveness.FRAMES_REQUIRED.values())

log = logging.getLogger("attendance.clock")

_REJECT_MESSAGES = {
    RejectReason.NO_MATCH: "Face did not match",
    RejectReason.AMBIGUOUS: "Face did not match",
    RejectReason.LIVENESS: "Liveness check failed. Please follow the on-screen action.",
    RejectReason.REPLAY: "Photo rejected. Use the live camera.",
}
# Liveness failures of a matching face are almost always the real employee doing the
# action a bit off; tell them exactly what to do differently.
_LIVENESS_HINTS = {
    "no_blink": "Blink not seen clearly. Hold the phone at arm's length and blink once, fully.",
    "eyes_not_open": "Keep your eyes wide open before and after the blink, "
                     "with the phone at eye level.",
    "no_smile": "Smile not seen clearly. Start with a relaxed face, then give a big smile.",
    "different_person": "Only the person clocking in should be in front of the camera.",
}


@router.get("/shared/staff", response_model=list[UserOut])
def shared_staff(sess: Session_ = Depends(current_session), db: Session = Depends(get_db)):
    """Staff without a phone, listed only on phones the admin marked as shared."""
    _require_own_phone(sess)
    if not sess.device.is_shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This phone is not a shared phone")
    users = db.scalars(
        select(User)
        .where(User.active.is_(True), User.has_phone.is_(False), User.role == Role.EMPLOYEE)
        .order_by(User.name)
    )
    return [user_out(u) for u in users]


@router.post("/challenge", response_model=ChallengeOut)
def challenge(
    body: ChallengeIn = Body(default_factory=ChallengeIn),
    sess: Session_ = Depends(current_session),
    db: Session = Depends(get_db),
) -> ChallengeOut:
    """Step 1 of clocking in: the server picks the live action (blink or smile)."""
    s = get_settings()
    _require_own_phone(sess)
    target = _resolve_target(db, sess, body.for_user_id)
    if not target.encodings:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{target.name} has no face enrolled yet")
    _check_lockout(db, sess, target)
    since = utcnow() - timedelta(minutes=s.challenge_window_minutes)
    issued = db.scalar(
        select(func.count(LivenessChallenge.id)).where(
            LivenessChallenge.issued_to_id == sess.user.id, LivenessChallenge.created_at >= since
        )
    )
    if issued >= s.challenge_limit:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Please wait a few minutes."
        )
    action = liveness.pick_action() if clock_rules.liveness_required(db) else liveness.NO_ACTION
    now = utcnow()
    ch = LivenessChallenge(
        id=secrets.token_urlsafe(32),
        user_id=target.id,
        issued_to_id=sess.user.id,
        device_pk=sess.device.id,
        action=action,
        created_at=now,
        expires_at=now + timedelta(seconds=s.liveness_challenge_seconds),
    )
    db.add(ch)
    db.commit()
    return ChallengeOut(
        challenge_id=ch.id,
        action=action,
        frames_required=0 if action == liveness.NO_ACTION else liveness.FRAMES_REQUIRED[action],
        expires_at=to_local(ch.expires_at),
        location_required=bool(clock_rules.active_offices(db)),
    )


@router.post("/clock", response_model=ClockResult)
def clock(
    image: UploadFile = File(...),
    frames: list[UploadFile] = File(default_factory=list),
    challenge_id: str = Form(..., max_length=64),
    for_user_id: int | None = Form(None),
    lat: float | None = Form(None),
    lng: float | None = Form(None),
    accuracy_m: float | None = Form(None),
    sess: Session_ = Depends(current_session),
    db: Session = Depends(get_db),
) -> ClockResult:
    """Step 2: final photo + live frames of the challenge action (none when liveness is
    off). Refused outright when offices are set up and the phone is outside all of them."""
    s = get_settings()
    _require_own_phone(sess)
    target = _resolve_target(db, sess, for_user_id)
    known = [e.encoding for e in target.encodings]
    if not known:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{target.name} has no face enrolled yet")
    if len(frames) > MAX_FRAMES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Too many frames")

    data = _read_limited(image)
    frame_data = [_read_limited(f) for f in frames]
    _check_lockout(db, sess, target)
    clock_rules.check_location(db, lat, lng, accuracy_m)
    ch = _consume_challenge(db, sess, target, challenge_id)
    live = ch.action != liveness.NO_ACTION

    try:
        final = engine.analyze(data)
        engine.check_quality(final, enroll=False)
    except engine.FaceError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    if len(frame_data) != (liveness.FRAMES_REQUIRED[liveness.Action(ch.action)] if live else 0):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Live camera frames are missing. Update the app."
        )
    sha = hashlib.sha256(data).hexdigest()
    hashes = {sha} | {hashlib.sha256(f).hexdigest() for f in frame_data}
    if len(hashes) != 1 + len(frame_data):
        reason: RejectReason | None = RejectReason.LIVENESS  # same picture sent as every frame
        frame_analyses = []
    else:
        reason = None
        try:
            frame_analyses = [engine.analyze(f, any_orientation=True) for f in frame_data]
        except engine.FaceError as e:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"Live frame unusable: {e}. Try again."
            )

    distance = engine.best_distance(known, final.encoding)
    if reason is None and faces.is_replay(db, target, final.encoding, sha):
        reason = RejectReason.REPLAY
    if reason is None and distance > s.face_tolerance:
        reason = RejectReason.NO_MATCH
    message = None
    if reason is None and live:
        verdict = liveness.verify(ch.action, frame_analyses, final)
        log.info(
            "liveness user=%s action=%s ok=%s problem=%s %s",
            target.id, ch.action, verdict.ok, verdict.problem, verdict.detail,
        )
        if not verdict.ok:
            reason = RejectReason.LIVENESS
            message = _LIVENESS_HINTS.get(verdict.problem)
    if reason is None:
        other = faces.closest_other_distance(db, target.id, final.encoding)
        if other < distance + s.face_ambiguity_margin:
            reason = RejectReason.AMBIGUOUS

    selfie = media.save_selfie(target.id, data)
    # Cooldown, IN/OUT alternation and insert must be one atomic step per employee, or
    # simultaneous requests all pass the cooldown check and record several INs.
    with named_lock(db, f"clock:{target.id}"):
        if reason is None:
            last = db.scalar(
                select(AttendanceEvent.ts)
                .where(
                    AttendanceEvent.user_id == target.id,
                    AttendanceEvent.status == EventStatus.ACCEPTED,
                )
                .order_by(AttendanceEvent.ts.desc())
                .limit(1)
            )
            if last and utcnow() - last < timedelta(seconds=s.clock_cooldown_seconds):
                media.delete_file(selfie)
                raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Already recorded just now")
        event = AttendanceEvent(
            user_id=target.id,
            clocked_by_id=sess.user.id,
            device_pk=sess.device.id,
            device_owner_name=sess.device.owner.name,
            type=next_event_type(db, target.id),
            status=EventStatus.ACCEPTED if reason is None else EventStatus.REJECTED,
            reason=reason or "",
            distance=round(distance, 4),
            liveness=ch.action,
            selfie_path=selfie,
            encoding=final.encoding,
            image_sha256=sha,
            lat=lat,
            lng=lng,
            accuracy_m=accuracy_m,
        )
        db.add(event)
        db.commit()

    if reason is not None:
        return ClockResult(
            accepted=False,
            employee_name=target.name,
            message=message or _REJECT_MESSAGES[reason],
        )
    return ClockResult(
        accepted=True,
        type=event.type,
        ts=to_local(event.ts),
        employee_name=target.name,
        message=f"{event.type} recorded",
    )


# The /me endpoints take no user id at all: they always read the logged-in user's own
# records, so an employee cannot ask for anyone else's attendance.


@router.get("/me/status", response_model=ClockStatusOut)
def my_status(sess: Session_ = Depends(current_session), db: Session = Depends(get_db)):
    """Clocked in or out right now. Employees may clock out and in again any number of
    times a day (errands, lunch); their hours are the sum of each IN->OUT."""
    nxt = next_event_type(db, sess.user.id)
    last = db.scalar(
        select(AttendanceEvent)
        .where(AttendanceEvent.user_id == sess.user.id,
               AttendanceEvent.status == EventStatus.ACCEPTED)
        .order_by(AttendanceEvent.ts.desc())
        .limit(1)
    )
    return ClockStatusOut(clocked_in=nxt == EventType.OUT, next_type=nxt,
                          since=to_local(last.ts) if last else None)


@router.get("/me/today", response_model=list[EventOut])
def my_today(sess: Session_ = Depends(current_session), db: Session = Depends(get_db)):
    return _own_events(db, sess, local_today())


@router.get("/me/day", response_model=list[EventOut])
def my_day(
    day: date = Query(...),
    sess: Session_ = Depends(current_session),
    db: Session = Depends(get_db),
):
    """My accepted IN/OUT events on one day."""
    return _own_events(db, sess, day)


@router.get("/me/history", response_model=HistoryOut)
def my_history(
    from_: date | None = Query(None, alias="from"),
    to: date | None = Query(None),
    sess: Session_ = Depends(current_session),
    db: Session = Depends(get_db),
):
    """My day-by-day attendance: IN/OUT times, hours, regular hours, overtime, status.
    Default range: this month. Pass ?from=YYYY-MM-DD&to=YYYY-MM-DD (max 366 days)."""
    first, last = history_range(from_, to)
    return history_out(db, sess.user, first, last)


def _own_events(db: Session, sess: Session_, day: date) -> list[EventOut]:
    return [
        EventOut(
            id=e.id,
            type=e.type,
            status=e.status,
            ts=to_local(e.ts),
            distance=None,
            liveness=e.liveness,
            device_owner_name=e.device_owner_name,
            clocked_by_name=e.clocked_by.name,
            selfie_url=None,
        )
        for e in accepted_events(db, sess.user.id, day)
    ]


def _read_limited(f: UploadFile) -> bytes:
    data = f.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Image too large")
    return data


def _check_lockout(db: Session, sess: Session_, target: User) -> None:
    """Too many rejected attempts -> pause. Stops guessing with many photos, and a
    shared-phone owner cycling through staff.

    Wrong face / look-alike / replayed photo: suspicious, low limit.
    Liveness only (the face matched, the blink/smile was not clear): almost always the
    real employee, so a separate, higher limit.
    """
    s = get_settings()
    since = utcnow() - timedelta(minutes=s.face_fail_window_minutes)
    rejected = select(func.count(AttendanceEvent.id)).where(
        AttendanceEvent.status == EventStatus.REJECTED, AttendanceEvent.ts >= since
    )
    suspicious = rejected.where(AttendanceEvent.reason != RejectReason.LIVENESS)
    liveness_only = rejected.where(AttendanceEvent.reason == RejectReason.LIVENESS)
    if (
        db.scalar(suspicious.where(AttendanceEvent.user_id == target.id)) >= s.face_fail_limit
        or db.scalar(liveness_only.where(AttendanceEvent.user_id == target.id))
        >= s.liveness_fail_limit
        or db.scalar(rejected.where(AttendanceEvent.clocked_by_id == sess.user.id))
        >= s.clocker_fail_limit
    ):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed attempts. Try again in {s.face_fail_window_minutes} minutes "
            "or ask the admin.",
        )


def _consume_challenge(
    db: Session, sess: Session_, target: User, challenge_id: str
) -> LivenessChallenge:
    """Mark the challenge used, atomically: a challenge works exactly once, even when the
    same request is sent several times at the same moment."""
    expired = HTTPException(
        status.HTTP_409_CONFLICT, "Liveness check expired or already used. Please try again."
    )
    ch = db.get(LivenessChallenge, challenge_id)
    if (
        not ch
        or ch.issued_to_id != sess.user.id
        or ch.device_pk != sess.device.id
        or ch.user_id != target.id
    ):
        raise expired
    now = utcnow()
    res = db.execute(
        update(LivenessChallenge)
        .where(
            LivenessChallenge.id == challenge_id,
            LivenessChallenge.used_at.is_(None),
            LivenessChallenge.expires_at > now,
        )
        .values(used_at=now)
    )
    db.commit()
    if res.rowcount != 1:
        raise expired
    return ch


def _require_own_phone(sess: Session_) -> None:
    """Anyone may log in on any phone, but clock in/out only on their registered phone
    (or, for staff without a phone, on a shared phone, operated by its owner)."""
    if sess.user.role == Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins do not clock in")
    if not owns_device(sess):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Clock in and out on your own registered phone. Changed phones? Ask the admin "
            "to reset your old one in Phones.",
        )


def _resolve_target(db: Session, sess: Session_, for_user_id: int | None) -> User:
    if for_user_id is None or for_user_id == sess.user.id:
        if sess.user.role == Role.ADMIN:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins do not clock in")
        return sess.user
    if not sess.device.is_shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This phone is not a shared phone")
    target = db.get(User, for_user_id)
    if not target or not target.active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    if target.has_phone or target.role != Role.EMPLOYEE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"{target.name} must clock in on their own phone"
        )
    return target
