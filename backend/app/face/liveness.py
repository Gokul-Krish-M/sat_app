"""Server-side liveness: verify the blink/smile the server asked for.

The phone used to decide liveness on its own and only sent a label ("blink"), which
anyone could fake with a direct API call and a still photo. Now:

1. The server picks the action (POST /attendance/challenge) and issues a one-time,
   short-lived challenge bound to the account, the phone and the person clocking in.
2. The phone sends live camera frames recorded while the action happened, plus the
   final photo.
3. The server measures the action itself from dlib landmarks on those frames and checks
   every frame shows the same person as the final photo.

A still photo (printed, on a screen, or downloaded) cannot produce the eye-closure or
mouth-width change, so it fails. Residual risk: a pre-recorded *video* of the employee
doing the right action on cue. Defeating that reliably needs depth / IR hardware or a
dedicated anti-spoofing model; the random action and the 90-second challenge window
make it harder, and rejected attempts are kept with selfies for the admin to review.
"""

import random
from enum import StrEnum

from app.core.config import get_settings
from app.face.engine import FaceAnalysis, best_distance


class Action(StrEnum):
    BLINK = "blink"
    SMILE = "smile"


# Frames the phone must send per action, in the order they were seen.
#   blink: [eyes open, eyes closed]   + final photo (eyes open again)
#   smile: [neutral face]             + final photo (smiling)
FRAMES_REQUIRED = {Action.BLINK: 2, Action.SMILE: 1}

_rng = random.SystemRandom()


def pick_action() -> Action:
    return _rng.choice(list(Action))


def verify(action: str, frames: list[FaceAnalysis], final: FaceAnalysis) -> str | None:
    """Return None when the action is verified, else a short failure reason."""
    s = get_settings()
    try:
        act = Action(action)
    except ValueError:
        return "unknown action"
    if len(frames) != FRAMES_REQUIRED[act]:
        return "wrong number of frames"

    # Every frame must be the same person as the final photo; otherwise someone could
    # blink in front of the camera and attach a (non-live) photo of the employee.
    for f in frames:
        if best_distance([final.encoding], f.encoding) > s.face_frame_tolerance:
            return "frames show a different person"

    if act is Action.BLINK:
        before, closed = frames
        open_ref = min(before.ear, final.ear)
        if open_ref < s.blink_open_min_ear:
            return "eyes not open before/after the blink"
        if closed.ear > open_ref * s.blink_closed_ratio:
            return "no blink seen"
        return None

    neutral = frames[0]
    if neutral.mouth_ratio <= 0 or final.mouth_ratio < neutral.mouth_ratio * s.smile_min_growth:
        return "no smile seen"
    return None
