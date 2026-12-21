import os
import threading
import time

import cv2
import numpy as np
import pytest

from beach_referee.video import (
    CameraConfig,
    CameraManager,
    CameraState,
    SourceError,
    SourceKind,
    VideoSource,
    opencv_source,
)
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


def _write_clip(path, n=10):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30, (160, 120))
    assert w.isOpened()
    for i in range(n):
        w.write(np.full((120, 160, 3), i * 20, np.uint8))
    w.release()


def _frame_ids(cap):
    ids = []
    while True:
        ok, img = cap.read()
        if not ok:
            return ids
        ids.append(round(float(img.mean()) / 20))


def test_rtsp_options_do_not_drop_first_frame_of_files(tmp_path, monkeypatch):
    """Depois de uma conexão RTSP, os arquivos continuam com todos os quadros."""
    monkeypatch.delenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", raising=False)
    path = tmp_path / "clip.avi"
    _write_clip(path)
    with pytest.raises(SourceError):
        OpenCVSource("rtsp://127.0.0.1:1/stream").open()
    assert "OPENCV_FFMPEG_CAPTURE_OPTIONS" not in os.environ
    cap = opencv_source.open_video_file(path)
    assert _frame_ids(cap) == list(range(10))
    cap.release()


def test_file_opened_during_rtsp_connection_does_not_see_its_options(monkeypatch):
    monkeypatch.delenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", raising=False)
    seen = {}
    connecting = threading.Event()

    def fake_capture(target, *_):
        seen[target] = os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS")
        if target.startswith("rtsp"):
            connecting.set()
            time.sleep(0.3)  # conexão em andamento, com as opções no ambiente

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", fake_capture)
    t = threading.Thread(target=opencv_source._open_rtsp, args=("rtsp://camera", []))
    t.start()
    assert connecting.wait(5)
    opencv_source.open_video_file("clip.avi")
    t.join(5)
    assert "nobuffer" in seen["rtsp://camera"]
    assert seen["clip.avi"] is None


def test_rtsp_keeps_user_ffmpeg_options(monkeypatch):
    monkeypatch.setenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;udp")
    with pytest.raises(SourceError):
        OpenCVSource("rtsp://127.0.0.1:1/stream").open()
    assert os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] == "rtsp_transport;udp"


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
