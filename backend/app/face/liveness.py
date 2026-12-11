"""Server-side liveness: verify the blink/smile the server asked for.

The phone used to decide liveness on its own and only sent a label ("blink"), which
anyone could fake with a direct API call and a still photo. Now:

1. The server picks the action (POST /attendance/challenge) and issues a one-time,
   short-lived challenge bound to the account, the phone and the person clocking in.
2. The phone sends live camera-stream frames grabbed at the exact moments of the
   action, plus the final photo.
3. The server measures the action itself from dlib landmarks on those frames and checks
   every frame shows the same person as the final photo.

The action is judged on the stream frames only, never on the final photo: the camera
takes the final photo ~0.5-1 s after the action, when a smile has already faded or the
eyes are still re-opening (measured on real attempts). All frames come from the same
stream at the same resolution, so their measurements are directly comparable.

A still photo (printed, on a screen, or downloaded) cannot produce the eye-closure or
mouth-width change, so it fails. Residual risk: a pre-recorded *video* of the employee
doing the right action on cue. Defeating that reliably needs depth / IR hardware or a
dedicated anti-spoofing model; the random action and the 90-second challenge window
make it harder, and rejected attempts are kept with selfies for the admin to review.
"""

import random
from dataclasses import dataclass
from enum import StrEnum

from app.core.config import get_settings
from app.face.engine import FaceAnalysis, best_distance


class Action(StrEnum):
    BLINK = "blink"
    SMILE = "smile"


# Liveness turned off by the admin: no action, no frames; the face match alone decides.
NO_ACTION = "none"


# Stream frames the phone must send per action, in the order they were seen.
#   blink: [eyes open, eyes closed, eyes open again]
#   smile: [neutral face, smiling face]
FRAMES_REQUIRED = {Action.BLINK: 3, Action.SMILE: 2}

_rng = random.SystemRandom()


def pick_action() -> Action:
    """A random action (only used while liveness is on)."""
    return _rng.choice(list(Action))


@dataclass
class Verdict:
    ok: bool
    problem: str = ""  # machine-readable: different_person / no_blink / eyes_not_open / ...
    detail: str = ""  # measurements, for the server log / threshold tuning


def verify(action: str, frames: list[FaceAnalysis], final: FaceAnalysis) -> Verdict:
    s = get_settings()
    try:
        act = Action(action)
    except ValueError:
        return Verdict(False, "unknown_action")
    if len(frames) != FRAMES_REQUIRED[act]:
        return Verdict(False, "wrong_frame_count")

    # Every frame must be the same person as the final photo; otherwise someone could
    # blink in front of the camera and attach a (non-live) photo of the employee.
    dists = [best_distance([final.encoding], f.encoding) for f in frames]
    if max(dists) > s.face_frame_tolerance:
        return Verdict(False, "different_person", f"frame distances {_fmt(dists)}")

    if act is Action.BLINK:
        before, closed, after = frames
        open_ref = min(before.ear, after.ear)
        detail = f"ear open {before.ear:.3f}/{after.ear:.3f} closed {closed.ear:.3f}"
        if open_ref < s.blink_open_min_ear:
            return Verdict(False, "eyes_not_open", detail)
        if closed.ear > open_ref * s.blink_closed_ratio:
            return Verdict(False, "no_blink", detail)
        return Verdict(True, detail=detail)

    neutral, smiling = frames
    detail = f"mouth neutral {neutral.mouth_ratio:.3f} smile {smiling.mouth_ratio:.3f}"
    if neutral.mouth_ratio <= 0 or smiling.mouth_ratio < neutral.mouth_ratio * s.smile_min_growth:
        return Verdict(False, "no_smile", detail)
    return Verdict(True, detail=detail)


def _fmt(xs: list[float]) -> str:
    return ", ".join(f"{x:.3f}" for x in xs)
