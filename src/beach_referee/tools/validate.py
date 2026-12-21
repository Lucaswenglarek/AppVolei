"""Relatório de precisão de um vídeo anotado (Fase 5).

    python -m beach_referee.tools.validate partida.mp4 --annotations partida.json \
        --court data/courts/quadra-principal.json --out relatorio.md

Roda o sistema inteiro no vídeo (detecção, contato, arbitragem) e compara com a
anotação feita na tela *Anotar* (ou gerada por `tools.export_synthetic`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from beach_referee.court import CourtCalibration
from beach_referee.storage import read_json
from beach_referee.validation import Annotations, analyze_video_for_report, compare, report_markdown


def main() -> None:
    ap = argparse.ArgumentParser(description="Compara o sistema com a anotação humana de um vídeo")
    ap.add_argument("video")
    ap.add_argument("--annotations", required=True, help="JSON da anotação")
    ap.add_argument("--court", help="JSON da calibração da quadra (sem ela não há dentro/fora)")
    ap.add_argument("--out", help="salva o relatório em Markdown (e o JSON completo ao lado)")
    ap.add_argument("--skip", type=float, default=1.0, help="segundos iniciais ignorados (padrão 1)")
    ap.add_argument("--max-frames", type=int)
    a = ap.parse_args()
    ann = Annotations.load(a.annotations)
    cal = CourtCalibration.from_dict(read_json(Path(a.court))) if a.court else None

    def progress(n: int, total: int) -> None:
        if n % 300 == 0:
            print(f"  {n}/{total or '?'} quadros", file=sys.stderr)

    run = analyze_video_for_report(a.video, cal, max_frames=a.max_frames, progress=progress)
    rep = compare(ann, run, cal, skip_s=a.skip)
    md = report_markdown(rep)
    sys.stdout.reconfigure(encoding="utf-8")
    print(md)
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
        Path(a.out).with_suffix(".json").write_text(json.dumps({"report": rep, "run": run}, indent=1,
                                                               ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
