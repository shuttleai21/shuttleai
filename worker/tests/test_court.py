"""Court fit on synthetic broadcast-like views (no video needed): known homography in, same one out."""
import cv2
import numpy as np
import pytest

from shuttleai import court


def render(H, w=1280, h=720, cut_near=True, seed=0):
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (60, 60, 70)                                       # wall
    floor = court.MODEL_SEGMENTS
    poly = cv2.perspectiveTransform(np.array([[(-2, -2)], [(8.1, -2)], [(8.1, 15.4)], [(-2, 15.4)]], np.float32), H)
    cv2.fillPoly(img, [poly.reshape(-1, 2).astype(np.int32)], (205, 150, 110))   # blue-ish floor (BGR)
    for x0, y0, x1, y1 in floor:
        a, b = cv2.perspectiveTransform(np.array([[(x0, y0)], [(x1, y1)]], np.float32), H).reshape(-1, 2)
        cv2.line(img, tuple(a.astype(int)), tuple(b.astype(int)), (235, 235, 235), 2, cv2.LINE_AA)
    img = cv2.GaussianBlur(img, (3, 3), 0)
    noise = rng.normal(0, 3, img.shape)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


def view(far_y, near_y, far_half_w, near_half_w, cx=640):
    """Homography from court metres to a view with the given far-baseline and near-short-line rows."""
    src = np.array([(0, 0), (6.1, 0), (0, 8.68), (6.1, 8.68)], np.float32)
    dst = np.array([(cx - far_half_w, far_y), (cx + far_half_w, far_y), (cx - near_half_w, near_y), (cx + near_half_w, near_y)], np.float32)
    return cv2.getPerspectiveTransform(src, dst)


@pytest.mark.parametrize("params", [(362, 536, 205, 485), (300, 520, 260, 560), (250, 600, 180, 420)])
def test_recovers_known_view(params):
    H = view(*params)
    fit = court.fit(render(H))
    assert fit is not None
    probe = np.array([(0, 0), (6.1, 0), (3.05, 6.7), (0, 8.68), (6.1, 8.68), (0.46, 4.72)], np.float32)
    err = np.linalg.norm(fit.to_image(probe) - cv2.perspectiveTransform(probe.reshape(-1, 1, 2), H).reshape(-1, 2), axis=1)
    assert err.max() < 4.0, err
    back = fit.to_court(fit.to_image(probe))
    assert np.abs(back - probe).max() < 1e-3


def test_no_court_returns_none_or_low_score():
    img = np.full((720, 1280, 3), (205, 150, 110), np.uint8)
    fit = court.fit(img)
    assert fit is None or fit.score < 0.2
