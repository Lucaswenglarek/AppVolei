"""Teste de estresse: liga cada perturbação da simulação separadamente (Fase 5).

    python -m beach_referee.tools.stress                 # todas, 720p30, um ciclo cada
    python -m beach_referee.tools.stress --only lighting,shake --out estresse.md

Mostra quais condições quebram o sistema ANTES de ir para a quadra. Cada linha é
uma rodada completa do roteiro (~63 s; ~87 s com "hard_play"), comparada com o
gabarito exato da simulação.

Lendo a tabela:
- "Rastreada" e "Objeto errado": qualidade do rastreamento (Fase 2);
- "Quiques": quiques achados / reais, e contatos falsos (Fase 3);
- "Ralis": decididos certo / ralis, decisões automáticas ERRADAS (o mais grave),
  revisões e ralis sem decisão (Fase 4).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from beach_referee.tools.evaluate import evaluate_synthetic
from beach_referee.video.synthetic import STRESS_OPTIONS, parse_stress

KEYS = [
    "tracking_rate", "false_track_frames", "detection_rate", "contact_recall", "false_contacts",
    "contact_error_m_p50", "contact_error_m_max", "call_accuracy", "rallies", "referee_correct",
    "referee_auto", "referee_auto_wrong", "referee_review", "referee_missed", "referee_false",
    "referee_false_auto", "landings", "ms_per_frame",
]


def run_one(args: tuple[str, int, int, float]) -> dict:
    name, width, height, fps = args
    stress = None if name == "baseline" else name
    t0 = time.perf_counter()
    r = evaluate_synthetic(seconds=None, width=width, height=height, fps=fps, stress=stress, with_rows=True)
    out = {"name": name, **{k: r.get(k) for k in KEYS}, "elapsed_s": round(time.perf_counter() - t0, 1)}
    out["hard_rallies"] = [
        {k: d.get(k) for k in ("rally", "truth_winner", "winner", "ok", "confidence", "reason")}
        for d in r["decisions"] if d.get("hard")
    ]
    return out


def _fmt(v, pct=False, cm=False) -> str:
    if v is None:
        return "—"
    if pct:
        return f"{100 * v:.1f}%"
    if cm:
        return f"{100 * v:.0f}"
    return str(v)


def verdict(r: dict) -> str:
    """Resumo de uma linha: o que esta perturbação faz com o sistema."""
    if r["referee_auto_wrong"] or r["referee_false_auto"]:
        return "**PERIGO: ponto automático errado**"
    problems = []
    if (r["tracking_rate"] or 0) < 0.9:
        problems.append("rastreamento cai")
    if (r["false_track_frames"] or 0) > 10:
        problems.append("segue objeto errado")
    if (r["contact_recall"] or 0) < 0.85:
        problems.append("perde quiques")
    if (r["false_contacts"] or 0) > 0:
        problems.append("contatos falsos")
    if r["rallies"] and (r["referee_missed"] or 0) > 0:
        problems.append("ralis sem decisão")
    if r["rallies"] and (r["referee_review"] or 0) > r["rallies"] / 2:
        problems.append("muita revisão")
    return ", ".join(problems) if problems else "ok"


def to_markdown(results: list[dict], width: int, height: int, fps: float) -> str:
    lines = [
        f"## Teste de estresse ({width}×{height} @ {fps:g} fps, simulação)",
        "",
        "| Perturbação | Rastreada | Objeto errado | Quiques | Falsos | Erro ponto med/máx (cm) | Ralis certos "
        "| Auto errados | Revisão | Sem decisão | Diagnóstico |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        label = "Sem perturbação" if r["name"] == "baseline" else (
            "Todas juntas" if r["name"] == "all" else STRESS_OPTIONS.get(r["name"], r["name"]))
        found = round((r["contact_recall"] or 0) * (r["landings"] or 0))
        lines.append(
            f"| {label} | {_fmt(r['tracking_rate'], pct=True)} | {r['false_track_frames']} "
            f"| {found}/{r['landings']} | {r['false_contacts']} "
            f"| {_fmt(r['contact_error_m_p50'], cm=True)} / {_fmt(r['contact_error_m_max'], cm=True)} "
            f"| {r['referee_correct']}/{r['rallies']} | {r['referee_auto_wrong']} | {r['referee_review']} "
            f"| {r['referee_missed']} | {verdict(r)} |"
        )
    hard = next((r for r in results if r["name"] == "hard_play"), None)
    if hard and hard["hard_rallies"]:
        lines += ["", "Ralis difíceis (`hard_play`):", ""]
        names = ["saque por baixo", "bloqueio que só raspa", "saque viagem com efeito"]
        for i, d in enumerate(hard["hard_rallies"]):
            res = "sem decisão" if d.get("winner") is None and d.get("ok") is None else (
                f"{'certo' if d['ok'] else 'ERRADO'} ({d['reason']}, conf. {round(100 * (d['confidence'] or 0))}%)")
            lines.append(f"- {names[i] if i < len(names) else d['rally']}: {res}")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="Teste de estresse da simulação: uma perturbação por vez")
    ap.add_argument("--only", default="", help="lista separada por vírgula (padrão: todas + 'all')")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--jobs", type=int, default=max(1, min(4, (os.cpu_count() or 2) - 1)))
    ap.add_argument("--out", help="salva a tabela em Markdown (e o JSON ao lado)")
    a = ap.parse_args()
    names = ["baseline", *sorted(parse_stress(a.only))] if a.only else ["baseline", *STRESS_OPTIONS, "all"]
    jobs = [(n, a.width, a.height, a.fps) for n in names]
    t0 = time.perf_counter()
    if a.jobs > 1:
        with ProcessPoolExecutor(a.jobs) as ex:
            results = list(ex.map(run_one, jobs))
    else:
        results = [run_one(j) for j in jobs]
    md = to_markdown(results, a.width, a.height, a.fps)
    sys.stdout.reconfigure(encoding="utf-8")
    print(md)
    print(f"({len(results)} rodadas em {time.perf_counter() - t0:.0f} s)")
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
        Path(a.out).with_suffix(".json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
