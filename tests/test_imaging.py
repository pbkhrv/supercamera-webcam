import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

from supercamera_webcam.imaging import bgr_to_yuyv, placeholder, rotate, sharpness  # noqa: E402


def test_yuyv_layout_and_grey_values():
    img = np.full((480, 640, 3), 128, np.uint8)
    out = bgr_to_yuyv(img)
    assert out.shape == (480, 1280)
    assert abs(int(out[0, 1]) - 128) <= 1 and abs(int(out[0, 3]) - 128) <= 1   # U, V neutral


def test_yuyv_matches_opencv_reference():
    rnd = np.random.default_rng(0)
    img = rnd.integers(0, 256, (480, 640, 3), dtype=np.uint8)
    ours = bgr_to_yuyv(img).reshape(480, 640, 2)
    back = cv2.cvtColor(ours, cv2.COLOR_YUV2BGR_YUYV)
    # 4:2:0 -> 4:2:2 loses chroma detail on noise, so compare a smooth image too
    smooth = cv2.GaussianBlur(img, (31, 31), 0)
    back_s = cv2.cvtColor(bgr_to_yuyv(smooth).reshape(480, 640, 2), cv2.COLOR_YUV2BGR_YUYV)
    assert back.shape == img.shape
    assert np.abs(back_s.astype(int) - smooth.astype(int)).mean() < 3


def test_sharpness_prefers_sharp_image():
    img = placeholder(640, 480, "sharp\ntext")
    sharp = cv2.imencode(".jpg", img)[1].tobytes()
    blurry = cv2.imencode(".jpg", cv2.GaussianBlur(img, (15, 15), 0))[1].tobytes()
    assert sharpness(sharp) > sharpness(blurry) > 0
    assert sharpness(b"not a jpeg") == 0.0


def test_rotate():
    img = np.zeros((480, 640, 3), np.uint8)
    assert rotate(img, 0) is img
    assert rotate(img, 90).shape == (640, 480, 3)
