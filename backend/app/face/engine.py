"""Face detection, encoding, quality and liveness metrics (face_recognition / dlib).

One detection pass per image produces a FaceAnalysis holding:
* the 128-d encoding used for matching,
* quality metrics (face size, brightness, sharpness) to reject unusable photos,
* landmark metrics used by the server-side liveness check (app.face.liveness):
  eye aspect ratio (blink) and mouth-width ratio (smile).
"""

import io
import warnings
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

# A photo bigger than this is refused before decoding (decompression-bomb guard).
MAX_PIXELS = 40_000_000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MIN_IMAGE_SIDE = 200


class FaceError(ValueError):
    """Image is unusable: not an image, no face, several faces, or too poor to trust."""


@dataclass
class FaceAnalysis:
    encoding: list[float]
    face_px: int  # face box width in the analysed image, pixels
    brightness: float  # mean luminance of the face, 0-255
    sharpness: float  # variance of the Laplacian of the face, normalised size
    ear: float  # eye aspect ratio (both eyes averaged); open ~0.25-0.35, closed < ~0.18
    mouth_ratio: float  # mouth width / distance between eye centres; grows when smiling


def load_image(data: bytes, max_side: int = 1024) -> np.ndarray:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            if img.format not in ALLOWED_FORMATS:
                raise FaceError("Unsupported image format (use JPEG or PNG)")
            if img.width * img.height > MAX_PIXELS:
                raise FaceError("Image is too large")
            img.load()
            img = ImageOps.exif_transpose(img)  # phone photos are often rotated via EXIF
    except FaceError:
        raise
    except Exception as e:  # noqa: BLE001 - corrupt/truncated/bomb: all "not a valid image"
        raise FaceError("Not a valid image") from e
    if min(img.size) < MIN_IMAGE_SIDE:
        raise FaceError("Image resolution is too low")
    img = img.convert("RGB")
    img.thumbnail((max_side, max_side))  # speeds up detection a lot
    return np.asarray(img)


def _dist(a, b) -> float:
    return float(np.linalg.norm(np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)))


def eye_aspect_ratio(eye: list[tuple[int, int]]) -> float:
    """Soukupova & Cech EAR on the 6 dlib eye points: vertical openness / eye width."""
    p1, p2, p3, p4, p5, p6 = eye
    width = _dist(p1, p4)
    if width == 0:
        return 0.0
    return (_dist(p2, p6) + _dist(p3, p5)) / (2.0 * width)


def mouth_ratio(landmarks: dict) -> float:
    """Mouth-corner distance relative to the distance between the eye centres.

    Scale-free, so frames of different resolution can be compared.
    """
    top = landmarks["top_lip"]
    left_corner, right_corner = top[0], top[6]
    le = np.mean(np.asarray(landmarks["left_eye"], dtype=np.float64), axis=0)
    re = np.mean(np.asarray(landmarks["right_eye"], dtype=np.float64), axis=0)
    eye_dist = _dist(le, re)
    return _dist(left_corner, right_corner) / eye_dist if eye_dist else 0.0


def _laplacian_var(gray: np.ndarray) -> float:
    g = gray.astype(np.float64)
    lap = (
        g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:] - 4.0 * g[1:-1, 1:-1]
    )
    return float(lap.var())


def _face_quality(image: np.ndarray, box: tuple[int, int, int, int]) -> tuple[float, float]:
    top, right, bottom, left = box
    h, w = image.shape[:2]
    crop = image[max(top, 0):min(bottom, h), max(left, 0):min(right, w)]
    if crop.size == 0:
        return 0.0, 0.0
    gray = Image.fromarray(crop).convert("L")
    brightness = float(np.asarray(gray, dtype=np.float64).mean())
    # Normalise size so sharpness does not depend on how big the face is.
    sharp = _laplacian_var(np.asarray(gray.resize((160, 160))))
    return brightness, sharp


def analyze(data: bytes, any_orientation: bool = False) -> FaceAnalysis:
    """Find exactly one face and measure it. Raises FaceError otherwise.

    any_orientation: also try the image rotated by 90/270/180 degrees. Used for raw
    camera-stream frames, whose rotation differs between phone models.
    """
    import face_recognition  # imported lazily: loading dlib models takes ~1s

    image = load_image(data)
    boxes = face_recognition.face_locations(image, number_of_times_to_upsample=1, model="hog")
    if not boxes and any_orientation:
        for k in (1, 3, 2):
            rotated = np.ascontiguousarray(np.rot90(image, k))
            boxes = face_recognition.face_locations(rotated, 1, model="hog")
            if boxes:
                image = rotated
                break
    if not boxes:
        raise FaceError("No face found")
    if len(boxes) > 1:
        raise FaceError("More than one face found")
    enc = face_recognition.face_encodings(image, known_face_locations=boxes, num_jitters=1)[0]
    lm = face_recognition.face_landmarks(image, face_locations=boxes, model="large")[0]
    top, right, bottom, left = boxes[0]
    brightness, sharpness = _face_quality(image, boxes[0])
    ear = (eye_aspect_ratio(lm["left_eye"]) + eye_aspect_ratio(lm["right_eye"])) / 2.0
    return FaceAnalysis(
        encoding=enc.tolist(),
        face_px=int(right - left),
        brightness=brightness,
        sharpness=sharpness,
        ear=ear,
        mouth_ratio=mouth_ratio(lm),
    )


def encode(data: bytes) -> list[float]:
    """Return the 128-d encoding of the single face in the image."""
    return analyze(data).encoding


def check_quality(a: FaceAnalysis, *, enroll: bool) -> None:
    """Reject photos that are too small, dark, bright or blurry to match reliably."""
    from app.core.config import get_settings

    s = get_settings()
    min_px = s.min_face_px_enroll if enroll else s.min_face_px_clock
    if a.face_px < min_px:
        raise FaceError("Face is too small or too far from the camera")
    if a.brightness < s.min_brightness:
        raise FaceError("Photo is too dark")
    if a.brightness > s.max_brightness:
        raise FaceError("Photo is too bright")
    if a.sharpness < s.min_sharpness:
        raise FaceError("Photo is blurry")


def best_distance(known: list[list[float]], candidate: list[float]) -> float:
    """Smallest Euclidean distance between the candidate and the enrolled encodings."""
    if not known:
        return float("inf")
    k = np.asarray(known, dtype=np.float64)
    c = np.asarray(candidate, dtype=np.float64)
    return float(np.min(np.linalg.norm(k - c, axis=1)))
