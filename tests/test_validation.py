"""Fase 5a: anotação, exportação da simulação, relatório de precisão e API da validação."""

from __future__ import annotations

import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from beach_referee.api.app import create_app
from beach_referee.court import CourtCalibration
from beach_referee.storage import read_json
from beach_referee.tools.export_synthetic import export_synthetic, synthetic_annotations
from beach_referee.validation import AnnotationError, Annotations, compare, report_markdown
from beach_referee.video.synthetic import SyntheticSource


# ------------------------------------------------------------------ formato
def test_annotation_validation_and_order():
    a = Annotations(video="v.mp4", fps=30, frames=300, events=[
        {"type": "rally_end", "frame": 50, "winner_side": "left", "reason": "in"},
        {"type": "ground", "frame": 50, "u": 10, "v": 20, "extra": "descartado"},
        {"type": "serve", "frame": 10, "side": "right"},
    ])
    assert [e["type"] for e in a.events] == ["serve", "ground", "rally_end"]
    assert "extra" not in a.events[1] and a.events[1]["rally"] is True
    assert a.counts() == {"serve": 1, "touch": 0, "ground": 1, "rally_end": 1}
    bad = [
        {"type": "chute", "frame": 1},
        {"type": "serve", "frame": 1},
        {"type": "ground", "frame": 1},
        {"type": "ground", "frame": 999, "u": 1, "v": 1},
        {"type": "rally_end", "frame": 1, "winner_side": "left", "reason": "sorte"},
    ]
    for ev in bad:
        with pytest.raises(AnnotationError):
            Annotations(video="v", fps=30, frames=300, events=[ev])


def test_annotation_roundtrip(tmp_path):
    a = Annotations(video="v.mp4", fps=25, frames=100, image_size=(640, 360),
                    events=[{"type": "touch", "frame": 3, "side": "left", "u": 5, "v": 6}])
    a.save(tmp_path / "a.json")
    b = Annotations.load(tmp_path / "a.json")
    assert b.events == a.events and b.fps == 25 and b.image_size == (640, 360) and b.updated_at
    with pytest.raises(AnnotationError):
        Annotations.from_dict({"format": "outro"})


# ----------------------------------------------------- gabarito da simulação
def test_synthetic_annotations_match_the_video():
    src = SyntheticSource(640, 360, 30)
    src.open()
    ann = synthetic_annotations(src, 30.0, "sim.mp4")
    c = ann.counts()
    assert c["serve"] >= 2 and c["rally_end"] >= 2 and c["ground"] >= c["rally_end"] and c["touch"] >= 2
    # cada fim de rali vem de um quique em jogo no mesmo quadro
    for end in ann.of("rally_end"):
        assert any(g["frame"] == end["frame"] and g["rally"] for g in ann.of("ground"))
    # o ponto anotado do quique é onde a bola está naquele quadro
    frames = {g["frame"]: g for g in ann.of("ground")}
    for n in range(max(frames) + 1):
        src.read()
        if n in frames:
            ball = src.last_truth["ball"]
            g = frames[n]
            assert ball is not None and abs(ball[0] - g["u"]) < 6 and abs(ball[1] - g["v"]) < 6


# ------------------------------------------------------------- comparação
def _run(contacts=(), decisions=(), events=(), fps=30.0):
    return {"video": "v.mp4", "fps": fps, "frames": 600, "image_size": None, "calibrated": False,
            "camera_3d": False, "review_threshold": 0.85, "contacts": list(contacts),
            "decisions": list(decisions), "referee_events": list(events), "tracked_frames": list(range(600)),
            "processing_fps": 100.0}


def test_compare_counts_hits_misses_and_wrong_auto():
    ann = Annotations(video="v.mp4", fps=30, frames=600, events=[
        {"type": "serve", "frame": 60, "side": "left"},
        {"type": "ground", "frame": 150, "u": 100, "v": 200},
        {"type": "rally_end", "frame": 150, "winner_side": "left", "reason": "in"},
        {"type": "serve", "frame": 240, "side": "right"},
        {"type": "ground", "frame": 330, "u": 300, "v": 210},
        {"type": "rally_end", "frame": 330, "winner_side": "right", "reason": "out"},
        {"type": "serve", "frame": 400, "side": "left"},
        {"type": "rally_end", "frame": 450, "winner_side": "right", "reason": "fault"},
        {"type": "serve", "frame": 480, "side": "left"},
        {"type": "ground", "frame": 560, "u": 50, "v": 50},
        {"type": "rally_end", "frame": 560, "winner_side": "left", "reason": "in"},
    ])
    contacts = [
        {"timestamp": 150 / 30 + 0.02, "image_point": [103, 204], "confidence": 0.95},
        {"timestamp": 330 / 30, "image_point": [300, 210], "confidence": 0.9},
        {"timestamp": 9.0, "image_point": [10, 10], "confidence": 0.3},  # falso
    ]
    decisions = [
        {"timestamp": 150 / 30 + 0.02, "winner_side": "left", "confidence": 1.0, "reason": "x", "decided_after_s": 0.5},
        {"timestamp": 330 / 30, "winner_side": "left", "confidence": 0.9, "reason": "x", "decided_after_s": 0.5},
        {"timestamp": 12.5, "winner_side": "left", "confidence": 0.6, "reason": "x"},  # sem fim de rali
    ]
    events = [{"kind": "serve", "t": 2.0}, {"kind": "serve", "t": 8.0}]
    rep = compare(ann, _run(contacts, decisions, events), None)
    b, r = rep["bounces"], rep["rallies"]
    assert (b["annotated"], b["found"], b["false"]) == (3, 2, 1)
    assert b["error_px_max"] == 5.0
    assert r["faults"] == 1 and r["decidable"] == 3
    assert (r["correct"], r["auto"], r["auto_wrong"], r["missed"]) == (1, 2, 1, 1)
    assert r["false"] == 1 and r["false_auto"] == 0
    assert rep["serves"] == {"annotated": 4, "recognized": 2}
    md = report_markdown(rep)
    assert "**1**" in md and "ERRADO (automático)" in md and "falta" in md


def test_compare_skips_rally_served_during_warmup():
    ann = Annotations(video="v.mp4", fps=30, frames=600, events=[
        {"type": "serve", "frame": 10, "side": "left"},
        {"type": "ground", "frame": 100, "u": 1, "v": 1},
        {"type": "rally_end", "frame": 100, "winner_side": "left", "reason": "in"},
    ])
    rep = compare(ann, _run(), None, skip_s=1.0)
    assert rep["rallies"]["decidable"] == 0 and rep["rallies"]["skipped_warmup"] == 1


# ------------------------------------------------- vídeo real de ponta a ponta
@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    d = tmp_path_factory.mktemp("export")
    return export_synthetic(d, seconds=20.0, width=640, height=360, fps=30)


def test_export_writes_readable_video_and_files(exported):
    cap = cv2.VideoCapture(exported["video"])
    assert cap.isOpened() and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 600
    cap.release()
    ann = Annotations.load(exported["annotations"])
    assert ann.source == "simulacao" and ann.frames == 600 and ann.counts()["rally_end"] >= 1
    cal = CourtCalibration.from_dict(read_json(__import__("pathlib").Path(exported["court"])))
    assert cal.camera() is not None


@pytest.mark.slow
def test_full_report_on_exported_video(exported):
    from beach_referee.validation import analyze_video_for_report

    cal = CourtCalibration.from_dict(read_json(__import__("pathlib").Path(exported["court"])))
    run = analyze_video_for_report(exported["video"], cal)
    rep = compare(Annotations.load(exported["annotations"]), run, cal)
    assert rep["rallies"]["auto_wrong"] == 0 and rep["rallies"]["false_auto"] == 0
    assert rep["bounces"]["found"] >= 2  # vídeo curto (20 s): poucos quiques
    assert rep["rallies"]["correct"] >= rep["rallies"]["decidable"] - 1


# ---------------------------------------------------------------------- API
def test_validation_api(tmp_path, exported):
    from pathlib import Path

    app = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app) as c:
        assert c.get("/api/validation/videos").json()["videos"] == []
        data = Path(exported["video"]).read_bytes()
        r = c.put("/api/validation/videos/upload", params={"filename": "Treino Sábado.mp4"}, content=data)
        assert r.status_code == 200, r.text
        name = r.json()["name"]
        assert name == "treino-sabado.mp4" and r.json()["frames"] == 600
        assert c.put("/api/validation/videos/upload", params={"filename": "x.txt"}, content=b"oi").status_code == 422
        assert c.put("/api/validation/videos/upload", params={"filename": "x.mp4"}, content=b"lixo").status_code == 422
        assert not list((tmp_path / "videos").glob("x*"))

        # quadros exatos: o 100 lido em sequência é igual ao 100 lido direto
        f100 = c.get(f"/api/validation/videos/videos/{name}/frame/100").content
        c.get(f"/api/validation/videos/videos/{name}/frame/5")
        again = c.get(f"/api/validation/videos/videos/{name}/frame/100").content
        a = cv2.imdecode(np.frombuffer(f100, np.uint8), cv2.IMREAD_COLOR)
        b = cv2.imdecode(np.frombuffer(again, np.uint8), cv2.IMREAD_COLOR)
        assert a.shape == (360, 640, 3) and np.abs(a.astype(int) - b.astype(int)).mean() < 1.0
        small = c.get(f"/api/validation/videos/videos/{name}/frame/0", params={"w": 320}).content
        assert cv2.imdecode(np.frombuffer(small, np.uint8), cv2.IMREAD_COLOR).shape[1] == 320
        assert c.get(f"/api/validation/videos/videos/{name}/frame/99999").status_code == 404
        assert c.get("/api/validation/videos/videos/..%2Fsettings.json/frame/0").status_code in (404, 422)
        assert c.get("/api/validation/videos/outra/x.mp4").status_code == 422

        # anotação: começa vazia, valida, salva
        empty = c.get(f"/api/validation/annotations/videos/{name}").json()
        assert empty["events"] == [] and empty["frames"] == 600
        assert c.post(f"/api/validation/report/videos/{name}", json={}).status_code == 422  # sem anotação
        bad = c.put(f"/api/validation/annotations/videos/{name}", json={"events": [{"type": "serve", "frame": 1}]})
        assert bad.status_code == 422
        events = read_json(Path(exported["annotations"]))["events"]
        ok = c.put(f"/api/validation/annotations/videos/{name}", json={"events": events, "source": "simulacao"})
        assert ok.status_code == 200 and len(ok.json()["events"]) == len(events)
        assert c.get("/api/validation/videos").json()["videos"][0]["annotation"]["events"] == len(events)

        # linhas da quadra (para guiar a anotação) com a calibração exportada
        court = read_json(Path(exported["court"]))
        court["name"] = "sim-teste"
        app.state.core.courts.save(court)
        lines = c.get(f"/api/validation/videos/videos/{name}/court", params={"court": "sim-teste"}).json()
        assert lines["court"] == "sim-teste" and len(lines["net_line"]) == 2

        # relatório em segundo plano
        r = c.post(f"/api/validation/report/videos/{name}", json={"court": "sim-teste"})
        assert r.status_code == 200
        for _ in range(240):
            st = c.get(f"/api/validation/report/videos/{name}").json()
            if st["job"]["state"] != "running":
                break
            time.sleep(0.5)
        assert st["job"]["state"] == "done", st["job"]
        rep = st["report"]
        assert rep["rallies"]["auto_wrong"] == 0 and rep["bounces"]["annotated"] >= 1
        assert st["marks"] and "Relatório de precisão" in st["markdown"]
        md = c.get(f"/api/validation/report/videos/{name}/markdown")
        assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]

        assert c.delete(f"/api/validation/videos/videos/{name}").status_code == 200
        assert c.get("/api/validation/videos").json()["videos"] == []
