"""Fase 5b: perturbações da simulação (teste de estresse)."""

from __future__ import annotations

import numpy as np
import pytest

from beach_referee.video.base import CameraConfig, SourceKind
from beach_referee.video.factory import create_source
from beach_referee.video.synthetic import (
    HARD_RALLIES,
    RALLIES,
    STRESS_OPTIONS,
    SyntheticSource,
    parse_stress,
)


def test_parse_stress():
    assert parse_stress(None) == frozenset()
    assert parse_stress("lighting, shake") == {"lighting", "shake"}
    assert parse_stress("all") == set(STRESS_OPTIONS)
    with pytest.raises(ValueError, match="desconhecida"):
        parse_stress("chuva")


@pytest.mark.parametrize("name", list(STRESS_OPTIONS))
def test_each_perturbation_renders_and_changes_the_image(name):
    base = SyntheticSource(640, 360, 30)
    s = SyntheticSource(640, 360, 30, stress=name)
    base.open()
    s.open()
    for _ in range(100):  # ~3,3 s: bola em voo no primeiro rali
        a, b = base.read(), s.read()
    assert b.shape == a.shape and b.dtype == np.uint8
    diff = np.abs(a.astype(int) - b.astype(int))
    if name == "motion_blur":
        assert diff.max() > 0  # muda só a região da bola
    elif name not in ("hard_play", "duplicate_frames"):
        assert diff.mean() > 0.05
    assert s.last_truth["phase"] in ("flight", "ground", "rest", "none")


def test_shake_moves_the_truth_with_the_image():
    s = SyntheticSource(640, 360, 30, stress="shake")
    base = SyntheticSource(640, 360, 30)
    s.open()
    base.open()
    for _ in range(100):
        s.read()
        base.read()
    a, b = s.last_truth["ball"], base.last_truth["ball"]
    assert a is not None and b is not None and a != b
    assert abs(a[0] - b[0]) < 5 and abs(a[1] - b[1]) < 5


def test_duplicate_frames_repeat_previous_image():
    s = SyntheticSource(320, 180, 30, stress="duplicate_frames")
    s.open()
    prev, dups = None, 0
    for _ in range(400):
        img = s.read()
        if s.last_truth.get("duplicate"):
            dups += 1
            assert np.array_equal(img, prev)
        prev = img
    assert 3 <= dups <= 30


def test_hard_play_adds_rallies_with_spin_and_light_touch():
    s = SyntheticSource(320, 180, 30, stress="hard_play")
    rallies = {e["rally"] for e in s.timeline.events if e.get("rally") is not None}
    assert len(rallies) == len(RALLIES) + len(HARD_RALLIES)
    hits = [e for e in s.timeline.events if e["type"] == "hit"]
    assert any(e.get("spin") for e in hits) and any(e.get("light") for e in hits)
    assert any(e.get("underhand") for e in hits)
    # efeito por cima faz a bola cair antes: a física continua coerente com o gabarito
    ground = [e for e in s.timeline.events if e["type"] == "ground" and e.get("hard") and e.get("first")]
    assert len(ground) == len(HARD_RALLIES)


def test_factory_passes_stress_and_validates():
    src = create_source(CameraConfig(kind=SourceKind.SYNTHETIC, source="lighting", width=320, height=180, fps=30))
    assert "Luz variando" in src.description
    with pytest.raises(ValueError):
        CameraConfig(kind=SourceKind.SYNTHETIC, source="chuva")


@pytest.mark.slow
def test_stress_runner_markdown():
    from beach_referee.tools.stress import run_one, to_markdown

    r = run_one(("compression", 640, 360, 30))
    md = to_markdown([r], 640, 360, 30)
    assert "Ruído + compressão forte" in md
    assert r["referee_auto_wrong"] == 0 and r["referee_false_auto"] == 0
