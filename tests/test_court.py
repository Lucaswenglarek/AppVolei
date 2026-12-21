import pytest

from beach_referee.court import (
    CalibrationError,
    CourtCalibration,
    LineCall,
    classify_court_point,
    signed_distance_to_court,
)
from beach_referee.court.geometry import apply_homography
from beach_referee.video.synthetic import SyntheticSource


@pytest.fixture
def synthetic():
    return SyntheticSource(1280, 720, 30)


@pytest.fixture
def calibration(synthetic):
    return CourtCalibration("teste", (1280, 720), synthetic.ground_truth_corners)


def test_image_to_court_matches_synthetic_ground_truth(synthetic, calibration):
    for court_pt in [(0, 0), (16, 8), (8, 4), (3.2, 6.1), (15.5, 0.5)]:
        img = apply_homography(synthetic.H_court_to_img, court_pt)
        x, y = calibration.image_to_court(tuple(img))
        assert x == pytest.approx(court_pt[0], abs=1e-3)
        assert y == pytest.approx(court_pt[1], abs=1e-3)


def test_net_points_refine_and_report_low_error(synthetic):
    net = [tuple(apply_homography(synthetic.H_court_to_img, p)) for p in [(8, 0), (8, 8)]]
    cal = CourtCalibration("teste", (1280, 720), synthetic.ground_truth_corners, net=net)
    err = cal.reprojection_error()
    assert err["max_px"] < 0.5


def test_bad_net_marking_shows_high_error(synthetic):
    net = [tuple(apply_homography(synthetic.H_court_to_img, p)) for p in [(6, 0), (10, 8)]]
    cal = CourtCalibration("teste", (1280, 720), synthetic.ground_truth_corners, net=net)
    assert cal.reprojection_error()["max_px"] > 10


def test_wrong_corner_order_rejected(synthetic):
    c = synthetic.ground_truth_corners
    with pytest.raises(CalibrationError):
        CourtCalibration("x", (1280, 720), [c[0], c[2], c[1], c[3]])


def test_needs_four_corners(synthetic):
    with pytest.raises(CalibrationError):
        CourtCalibration("x", (1280, 720), synthetic.ground_truth_corners[:3])


def test_scaled_calibration_is_equivalent(calibration, synthetic):
    big = calibration.scaled_to(1920, 1080)
    img = apply_homography(synthetic.H_court_to_img, (5.0, 2.0))
    x1, y1 = calibration.image_to_court(tuple(img))
    x2, y2 = big.image_to_court((img[0] * 1.5, img[1] * 1.5))
    assert (x1, y1) == pytest.approx((x2, y2), abs=1e-6)


def test_serialization_roundtrip(calibration):
    again = CourtCalibration.from_dict(calibration.to_dict())
    assert again.image_to_court((640, 600)) == pytest.approx(calibration.image_to_court((640, 600)))


def test_overlay_lines_structure(calibration):
    ov = calibration.overlay_lines(grid_step=1.0)
    assert len(ov["outline"]) == 4
    assert len(ov["net"]) == 1
    assert len(ov["grid"]) == 14 + 7  # 15 linhas internas em x menos a rede, 7 em y


# ------------------------------------------------------------- dentro / fora
def test_signed_distance():
    assert signed_distance_to_court(8, 4, 16, 8) == pytest.approx(4)
    assert signed_distance_to_court(0.3, 4, 16, 8) == pytest.approx(0.3)
    assert signed_distance_to_court(-0.5, 4, 16, 8) == pytest.approx(-0.5)
    assert signed_distance_to_court(-3, -4, 16, 8) == pytest.approx(-5)


def test_inside_and_outside_calls():
    assert classify_court_point(4, 4).call == LineCall.IN
    assert classify_court_point(17, 4).call == LineCall.OUT
    assert classify_court_point(4, -0.5).call == LineCall.OUT


def test_ball_on_line_is_in():
    # centro do contato 3 cm além da borda externa da linha: a área de contato (5 cm) ainda toca
    assert classify_court_point(16.03, 4, contact_radius=0.05).call == LineCall.IN
    assert classify_court_point(16.0, 4).call == LineCall.IN
    assert classify_court_point(16.08, 4, contact_radius=0.05).call == LineCall.OUT


def test_near_line_flag_for_review():
    c = classify_court_point(16.06, 4, contact_radius=0.05, uncertainty=0.10)
    assert c.call == LineCall.OUT and c.near_line
    assert not classify_court_point(12, 4, uncertainty=0.10).near_line


def test_side_detection():
    assert classify_court_point(3, 4).side == "left"
    assert classify_court_point(12, 4).side == "right"
