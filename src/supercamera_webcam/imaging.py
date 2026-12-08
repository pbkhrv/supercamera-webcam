"""Small OpenCV helpers: decoding, rotation, sharpness, YUYV conversion."""

from __future__ import annotations

import cv2
import numpy as np

ROTATIONS = {0: None, 90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180,
             270: cv2.ROTATE_90_COUNTERCLOCKWISE}


def decode(jpeg: bytes):
    """JPEG bytes -> BGR ndarray (None if undecodable)."""
    return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)


def rotate(img, degrees: int):
    code = ROTATIONS[degrees]
    return img if code is None else cv2.rotate(img, code)


def sharpness(jpeg: bytes) -> float:
    """Variance of the Laplacian on a half-size grayscale decode: higher = sharper."""
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_2)
    return float(cv2.Laplacian(img, cv2.CV_64F).var()) if img is not None else 0.0


def bgr_to_yuyv(img):
    """BGR image -> packed YUYV (YUY2), BT.601 limited range, shape (h, w*2)."""
    h, w = img.shape[:2]
    i420 = cv2.cvtColor(img, cv2.COLOR_BGR2YUV_I420)          # Y plane, then U, V at 1/4
    y = i420[:h]
    u = i420[h:h + h // 4].reshape(h // 2, w // 2).repeat(2, axis=0)
    v = i420[h + h // 4:].reshape(h // 2, w // 2).repeat(2, axis=0)
    out = np.empty((h, w * 2), np.uint8)
    out[:, 0::2] = y
    out[:, 1::4] = u
    out[:, 3::4] = v
    return out


def placeholder(w: int, h: int, text: str):
    """A dark card with centred text, shown while the camera is unavailable."""
    img = np.full((h, w, 3), 40, np.uint8)
    lines = text.split("\n")
    for i, line in enumerate(lines):
        (tw, th), _ = cv2.getTextSize(line, cv2.FONT_HERSHEY_SIMPLEX, 0.8, 2)
        y = h // 2 - 10 + (i - (len(lines) - 1) / 2) * 40
        cv2.putText(img, line, ((w - tw) // 2, int(y) + th // 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2, cv2.LINE_AA)
    return img
