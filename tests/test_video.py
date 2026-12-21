import time

import cv2
import numpy as np
import pytest

from beach_referee.video import CameraConfig, CameraManager, CameraState, SourceKind, VideoSource
from beach_referee.video.health import assess_frame, stream_issues
from beach_referee.video.opencv_source import OpenCVSource
from beach_referee.video.synthetic import SyntheticSource


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_camera_config_validation():
    with pytest.raises(ValueError):
        CameraConfig(kind=SourceKind.RTSP, source="http://x")
    with pytest.raises(ValueError):
        CameraConfig(kind=SourceKind.USB, source="abc")
    with pytest.raises(ValueError):
        CameraConfig(kind=SourceKind.IP, source="")
    c = CameraConfig.from_dict({"kind": "usb", "source": 1})
    assert c.source == "1" and c.to_dict()["kind"] == "usb"


def test_synthetic_source_produces_frames():
    s = SyntheticSource(640, 360, 30)
    s.open()
    frames = [s.read() for _ in range(5)]
    assert all(f is not None and f.shape == (360, 640, 3) for f in frames)
    assert not np.array_equal(frames[0], frames[4])  # bola em movimento


def test_manager_connects_and_measures_fps():
    mgr = CameraManager()
    mgr.connect(CameraConfig(kind=SourceKind.SYNTHETIC, width=320, height=180, fps=30))
    try:
        assert wait_for(lambda: mgr.status()["frames"] > 10)
        st = mgr.status()
        assert st["state"] == "connected"
        assert st["resolution"] == [320, 180]
        assert wait_for(lambda: mgr.status()["fps"] > 15)
        assert any("Resolução baixa" in i for i in mgr.status()["issues"])
    finally:
        mgr.disconnect()
    assert mgr.status()["state"] == "disconnected"


class FlakySource(VideoSource):
    """Entrega alguns frames e depois para (simula cabo/sinal perdido)."""

    is_live = True

    def __init__(self, frames=5):
        self.left = frames

    def open(self):
        pass

    def read(self):
        if self.left > 0:
            self.left -= 1
            time.sleep(0.01)
            return np.full((120, 160, 3), 128, np.uint8)
        time.sleep(0.01)
        return None

    def close(self):
        pass


def test_manager_detects_signal_loss_and_reconnects():
    opened = []

    def factory(cfg):
        opened.append(1)
        return FlakySource()

    mgr = CameraManager(factory, signal_timeout=0.2, reconnect_delay=0.1)
    mgr.connect(CameraConfig(kind=SourceKind.SYNTHETIC))
    try:
        assert wait_for(lambda: len(opened) >= 2, timeout=5)
        assert mgr.status()["reconnects"] >= 1
    finally:
        mgr.disconnect()


def test_manager_reports_error_when_source_cannot_open():
    mgr = CameraManager(reconnect_delay=0.1)
    mgr.connect(CameraConfig(kind=SourceKind.FILE, source="nao_existe.mp4"))
    try:
        assert wait_for(lambda: mgr.status()["state"] == CameraState.ERROR.value)
        assert "não encontrado" in mgr.status()["message"]
    finally:
        mgr.disconnect()


def test_unreachable_network_camera_fails_fast():
    from beach_referee.video.base import SourceError

    src = OpenCVSource("rtsp://127.0.0.1:1/stream")
    t0 = time.monotonic()
    with pytest.raises(SourceError):
        src.open()
    assert time.monotonic() - t0 < 15  # sem timeout o FFmpeg pode levar ~30 s


def test_file_source_reads_and_ends(tmp_path):
    path = str(tmp_path / "clip.avi")
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 30, (160, 120))
    if not w.isOpened():
        pytest.skip("Codec MJPG indisponível neste ambiente")
    for i in range(10):
        w.write(np.full((120, 160, 3), i * 20, np.uint8))
    w.release()
    src = OpenCVSource(path, is_file=True, loop=False)
    src.open()
    n = 0
    while src.read() is not None:
        n += 1
    assert n == 10 and src.finished
    src.close()


def test_quality_assessment_flags_dark_and_flat_images():
    dark = np.zeros((360, 640, 3), np.uint8)
    q = assess_frame(dark)
    assert "Imagem muito escura" in q.issues
    assert any("desfocada" in i for i in q.issues)
    s = SyntheticSource(640, 360)
    s.open()
    assert assess_frame(s.read()).issues == []


def test_stream_issues():
    assert stream_issues(1920, 1080, 60) == []
    assert len(stream_issues(640, 480, 15)) == 2
