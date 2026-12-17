"""Auto-reframe 16:9 -> 9:16 by following the speaker's face.

Faces are found with OpenCV's YuNet detector (the ~230 KB model is downloaded once into
~/.cache/autoclipper). The crop window moves like a camera operator: it holds still until
the subject drifts out of a dead-zone, then eases over. If faces can't be found, the
caller falls back to the "blur" layout.
"""
from __future__ import annotations

import urllib.request
from pathlib import Path

import numpy as np

YUNET_URL = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
             "face_detection_yunet/face_detection_yunet_2023mar.onnx")
CACHE = Path.home() / ".cache" / "autoclipper"


def _detector(width: int, height: int):
    import cv2

    model = CACHE / "face_detection_yunet_2023mar.onnx"
    if not model.exists() or model.stat().st_size < 100_000:
        CACHE.mkdir(parents=True, exist_ok=True)
        try:
            urllib.request.urlretrieve(YUNET_URL, model)
        except Exception as e:  # network blocked etc.
            print(f"  face model download failed ({e}); using center/blur framing")
            return None
    try:
        return cv2.FaceDetectorYN.create(str(model), "", (width, height), 0.7, 0.3, 50)
    except Exception as e:
        print(f"  face detector unavailable ({e})")
        return None


def track_faces(video: str, start: float, end: float, sample_fps: float = 3.0,
                det_width: int = 480) -> tuple[list[tuple[float, float]], float]:
    """Return ([(abs_time, center_x_fraction)], fraction_of_samples_with_a_face)."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return [], 0.0
    w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
    h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    scale = det_width / w
    dw, dh = int(w * scale), int(h * scale)
    det = _detector(dw, dh)
    if det is None:
        cap.release()
        return [], 0.0

    pts: list[tuple[float, float]] = []
    hits = total = 0
    prev_x: float | None = None
    t = start
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    step = 1.0 / sample_fps
    while t < end:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            break
        total += 1
        small = cv2.resize(frame, (dw, dh))
        _, faces = det.detect(small)
        if faces is not None and len(faces):
            # prefer the biggest face; break ties toward the previous position (stickiness)
            def rank(f):
                area = f[2] * f[3]
                cx = (f[0] + f[2] / 2) / dw
                return area * (1.0 - 0.5 * abs(cx - prev_x) if prev_x is not None else 1.0)
            f = max(faces, key=rank)
            cx = float((f[0] + f[2] / 2) / dw)
            prev_x = cx
            hits += 1
            pts.append((t, cx))
        elif prev_x is not None:
            pts.append((t, prev_x))
        t += step
    cap.release()
    return pts, (hits / total if total else 0.0)


def smooth_path(pts: list[tuple[float, float]], crop_frac: float, dead_zone: float = 0.08,
                ease: float = 0.25) -> list[tuple[float, float]]:
    """Camera-operator smoothing. Returns [(t, left_edge_fraction)]."""
    if not pts:
        return []
    xs = np.array([p[1] for p in pts])
    # median filter kills single-frame detector jumps
    k = 5
    padded = np.pad(xs, (k // 2, k // 2), mode="edge")
    xs = np.array([np.median(padded[i:i + k]) for i in range(len(xs))])
    cam = xs[0]
    out = []
    for (t, _), x in zip(pts, xs):
        if abs(x - cam) > dead_zone:
            cam += (x - cam) * ease
        left = float(np.clip(cam - crop_frac / 2, 0.0, 1.0 - crop_frac))
        out.append((t, left))
    return out
