import numpy as np
import pytest

from beach_referee.court.geometry import (
    HomographyError,
    apply_homography,
    compute_homography,
    polygon_is_convex,
)

COURT = [(0, 0), (16, 0), (16, 8), (0, 8)]
IMAGE = [(100, 900), (1800, 900), (1500, 420), (400, 420)]


def test_exact_four_points_roundtrip():
    H = compute_homography(IMAGE, COURT)
    out = apply_homography(H, IMAGE)
    assert np.allclose(out, COURT, atol=1e-6)
    Hi = np.linalg.inv(H)
    back = apply_homography(Hi, COURT)
    assert np.allclose(back, IMAGE, atol=1e-4)


def test_single_point_shape():
    H = compute_homography(IMAGE, COURT)
    p = apply_homography(H, IMAGE[0])
    assert p.shape == (2,)


def test_least_squares_with_extra_points_and_noise():
    H_true = compute_homography(COURT, IMAGE)
    court_pts = COURT + [(8, 0), (8, 8), (4, 4), (12, 2)]
    img_pts = apply_homography(H_true, court_pts)
    rng = np.random.default_rng(1)
    noisy = img_pts + rng.normal(0, 0.5, img_pts.shape)
    H = compute_homography(noisy, court_pts)
    est = apply_homography(H, img_pts)
    assert np.max(np.linalg.norm(est - np.asarray(court_pts), axis=1)) < 0.05


@pytest.mark.parametrize(
    "src",
    [
        [(0, 0), (1, 1), (2, 2), (3, 3)],  # colineares
        [(0, 0), (0, 0), (0, 0), (0, 0)],
        [(0, 0), (1, 0)],
    ],
)
def test_degenerate_inputs_raise(src):
    with pytest.raises(HomographyError):
        compute_homography(src, COURT[: len(src)])


def test_convexity():
    assert polygon_is_convex(IMAGE)
    crossed = [IMAGE[0], IMAGE[2], IMAGE[1], IMAGE[3]]
    assert not polygon_is_convex(crossed)
