"""Tests against the real dlib engine.

Threshold tuning with real staff photos: put images in FACE_TEST_DIR as
<person>_<n>.jpg (e.g. asha_1.jpg, asha_2.jpg, bala_1.jpg) and run pytest -s.

Real liveness/replay/quality checks: set FACE_SAMPLES_DIR to a folder with the sample
photos of the face_recognition project (obama.jpg = smiling, obama2.jpg = neutral,
biden.jpg): https://github.com/ageitgey/face_recognition/tree/master/examples
"""

import io
import itertools
import os
from pathlib import Path

import pytest
from PIL import Image, ImageEnhance, ImageFilter

from app.core.config import get_settings
from app.face import engine, liveness


def _jpeg(color=(200, 200, 200), size=(400, 400), fmt="JPEG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def test_blank_image_has_no_face():
    with pytest.raises(engine.FaceError, match="No face"):
        engine.encode(_jpeg())


def test_garbage_bytes_rejected():
    with pytest.raises(engine.FaceError, match="valid image"):
        engine.encode(b"not an image")


def test_unsupported_format_rejected():
    with pytest.raises(engine.FaceError, match="Unsupported"):
        engine.load_image(_jpeg(fmt="GIF"))


def test_low_resolution_rejected():
    with pytest.raises(engine.FaceError, match="resolution"):
        engine.load_image(_jpeg(size=(120, 120)))


def test_decompression_bomb_rejected(monkeypatch):
    monkeypatch.setattr(engine, "MAX_PIXELS", 100_000)
    with pytest.raises(engine.FaceError, match="too large"):
        engine.load_image(_jpeg(size=(400, 400)))


def test_truncated_image_rejected():
    with pytest.raises(engine.FaceError, match="valid image"):
        engine.load_image(_jpeg()[:200])


def test_best_distance():
    a, b = [0.0] * 128, [0.1] * 128
    assert engine.best_distance([a, b], b) == 0.0
    assert engine.best_distance([], a) == float("inf")


def test_eye_aspect_ratio_open_vs_closed():
    # 6 dlib eye points: corners at x=0 / x=30, lids at +-y
    open_eye = [(0, 0), (10, -6), (20, -6), (30, 0), (20, 6), (10, 6)]
    closed = [(0, 0), (10, -1), (20, -1), (30, 0), (20, 1), (10, 1)]
    assert engine.eye_aspect_ratio(open_eye) == pytest.approx(0.4)
    assert engine.eye_aspect_ratio(closed) < 0.1


def _fa(enc_shift=0.0, ear=0.3, mouth=0.9):
    return engine.FaceAnalysis([enc_shift] + [0.0] * 127, 200, 120, 100, ear, mouth)


def test_liveness_rules_unit():
    def v(action, frames, final=None):
        return liveness.verify(action, frames, final or _fa()).problem

    o, c = _fa(ear=0.3), _fa(ear=0.1)
    assert v("blink", [o, c, o]) == ""
    assert v("blink", [o, _fa(ear=0.28), o]) == "no_blink"
    assert v("blink", [_fa(ear=0.1), _fa(ear=0.05), _fa(ear=0.1)]) == "eyes_not_open"
    assert v("blink", [o, c, c]) == "eyes_not_open"  # never re-opened
    # Narrow eyes (open ~0.16) still work when the blink is clear
    assert v("blink", [_fa(ear=0.16), _fa(ear=0.06), _fa(ear=0.17)]) == ""
    assert v("blink", [o, c]) == "wrong_frame_count"
    # The final photo is NOT used for the action (it is taken too late)
    assert v("blink", [o, c, o], _fa(ear=0.1)) == ""
    assert v("smile", [_fa(mouth=0.9), _fa(mouth=1.1)], _fa(mouth=0.9)) == ""
    assert v("smile", [_fa(mouth=0.9), _fa(mouth=0.92)]) == "no_smile"
    assert v("smile", [_fa(enc_shift=1.0, mouth=0.9), _fa(mouth=1.1)]) == "different_person"
    assert v("wink", []) == "unknown_action"
    assert "mouth neutral 0.900 smile 1.100" in liveness.verify(
        "smile", [_fa(mouth=0.9), _fa(mouth=1.1)], _fa()).detail


# ---------------- real photos ----------------

SAMPLES = os.environ.get("FACE_SAMPLES_DIR")
needs_samples = pytest.mark.skipif(not SAMPLES, reason="FACE_SAMPLES_DIR not set")


def _sample(name: str) -> bytes:
    return (Path(SAMPLES) / name).read_bytes()


def _variant(data: bytes, fn) -> bytes:
    img = fn(Image.open(io.BytesIO(data)).convert("RGB"))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


@needs_samples
def test_real_smile_liveness():
    neutral, smiling = engine.analyze(_sample("obama2.jpg")), engine.analyze(_sample("obama.jpg"))
    assert liveness.verify("smile", [neutral, smiling], neutral).ok
    assert liveness.verify("smile", [smiling, neutral], neutral).problem == "no_smile"
    assert liveness.verify("smile", [neutral, neutral], neutral).problem == "no_smile"


@needs_samples
def test_real_frames_of_another_person_fail_liveness():
    other, smiling = engine.analyze(_sample("biden.jpg")), engine.analyze(_sample("obama.jpg"))
    assert liveness.verify("smile", [other, smiling], smiling).problem == "different_person"


@needs_samples
def test_real_resized_copy_counts_as_replay_but_new_photo_does_not():
    tol = get_settings().face_replay_distance
    original = engine.analyze(_sample("obama.jpg")).encoding
    copy = engine.analyze(
        _variant(_sample("obama.jpg"), lambda i: i.resize((i.width * 3 // 4, i.height * 3 // 4)))
    ).encoding
    other_photo = engine.analyze(_sample("obama2.jpg")).encoding
    assert engine.best_distance([original], copy) < tol
    assert engine.best_distance([original], other_photo) > tol


@needs_samples
def test_real_same_person_matches_and_other_person_does_not():
    s = get_settings()
    a, b = engine.analyze(_sample("obama.jpg")), engine.analyze(_sample("obama2.jpg"))
    c = engine.analyze(_sample("biden.jpg"))
    assert engine.best_distance([a.encoding], b.encoding) <= s.face_tolerance
    assert engine.best_distance([a.encoding], c.encoding) > s.duplicate_face_tolerance


@needs_samples
def test_real_quality_checks():
    good = engine.analyze(_sample("obama.jpg"))
    engine.check_quality(good, enroll=True)
    blurred = engine.analyze(_variant(_sample("obama.jpg"),
                                      lambda i: i.filter(ImageFilter.GaussianBlur(4))))
    with pytest.raises(engine.FaceError, match="blurry"):
        engine.check_quality(blurred, enroll=False)
    dark = engine.analyze(_variant(_sample("obama.jpg"),
                                   lambda i: ImageEnhance.Brightness(i).enhance(0.2)))
    with pytest.raises(engine.FaceError, match="dark|blurry"):
        engine.check_quality(dark, enroll=False)


@needs_samples
def test_real_duplicate_enrollment_detected_across_different_photos():
    """Enroll with obama.jpg-based photos, then try enrolling obama2.jpg (a different
    photo: other day, lighting, expression) for another employee."""
    s = get_settings()
    enrolled = [engine.analyze(_sample("obama.jpg")).encoding]
    new = [engine.analyze(_sample("obama2.jpg")).encoding,
           engine.analyze(_variant(_sample("obama2.jpg"),
                                   lambda i: ImageEnhance.Brightness(i).enhance(0.6))).encoding,
           engine.analyze(_variant(_sample("obama2.jpg"),
                                   lambda i: i.transpose(Image.Transpose.FLIP_LEFT_RIGHT))).encoding]
    dists = sorted(engine.best_distance(enrolled, e) for e in new)
    assert dists[len(dists) // 2] <= s.duplicate_face_tolerance
    other = [engine.analyze(_sample("biden.jpg")).encoding]
    assert engine.best_distance(enrolled, other[0]) > s.duplicate_face_tolerance


@pytest.mark.skipif(not os.environ.get("FACE_TEST_DIR"), reason="FACE_TEST_DIR not set")
def test_real_faces_threshold():
    tol = get_settings().face_tolerance
    files = sorted(Path(os.environ["FACE_TEST_DIR"]).glob("*.jp*g"))
    encs = {f: engine.encode(f.read_bytes()) for f in files}
    person = lambda f: f.stem.rsplit("_", 1)[0]  # noqa: E731
    same, diff = [], []
    for f1, f2 in itertools.combinations(files, 2):
        d = engine.best_distance([encs[f1]], encs[f2])
        (same if person(f1) == person(f2) else diff).append((d, f1.name, f2.name))
    print(f"\nsame-person max distance: {max(same, default=None)}")
    print(f"different-person min distance: {min(diff, default=None)}")
    assert all(d <= tol for d, *_ in same), "same person rejected; raise FACE_TOLERANCE"
    assert all(d > tol for d, *_ in diff), "different people matched; lower FACE_TOLERANCE"


@needs_samples
def test_real_rotated_stream_frame_is_found_when_allowed():
    """Camera-stream frames may arrive sideways depending on the phone model."""
    sideways = _variant(_sample("obama2.jpg"), lambda i: i.rotate(90, expand=True))
    with pytest.raises(engine.FaceError, match="No face"):
        engine.analyze(sideways)
    upright = engine.analyze(_sample("obama2.jpg"))
    found = engine.analyze(sideways, any_orientation=True)
    assert engine.best_distance([upright.encoding], found.encoding) < 0.1
