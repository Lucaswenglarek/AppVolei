"""Arbitragem automática (Fase 4): do contato com a areia ao ponto.

Regras usadas (vôlei de praia):
- bola que toca a areia DENTRO da quadra: ponto da equipe do OUTRO lado;
- bola que toca a areia FORA: ponto do adversário de quem tocou por último.

Para isso o motor acompanha o rali:

    AGUARDANDO SAQUE ──saque detectado──▶ RALI EM JOGO ──contato──▶ decisão ─▶ AGUARDANDO SAQUE
                                              │
                                              └── bola some > 1,5 s / rali longo demais ─▶ AGUARDANDO SAQUE

Só contatos dentro de um rali viram decisão. Isso evita marcar ponto quando a
bola é devolvida ao sacador e cai na areia entre os ralis.

Cada contato espera uma janela curta (`confirm_s`) antes de virar decisão: se
nesse tempo a bola SOBE (mais que `continue_rise_m`), ela continuou em jogo
(defesa rente à areia confundida com quique) e o contato é descartado. Um quique
de verdade na areia sobe poucos centímetros.

Cada trecho de trajetória entre duas quebras é ajustado em 3D (gravidade +
arrasto), e o início do trecho é o TOQUE: posição (de que lado da rede), altura
e velocidade. Saque = toque atrás da linha de fundo, alto, rápido, em direção à rede.

O motor decide por LADO (esquerda/direita na imagem); quem está em cada lado é
informação do placar (inclui as trocas de lado), convertida por quem chama.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from beach_referee.court import CourtCalibration
from beach_referee.court.camera import CameraModel, fit_ballistic_drag, integrate_drag
from beach_referee.vision.interfaces import BallTrack, ContactEvent, RefereeDecision

SIDE_NAME = {"left": "esquerda", "right": "direita"}  # "quadra da ...", "equipe da ..."
SIDE_ADJ = {"left": "esquerdo", "right": "direito"}  # "lado ..."


def other_side(side: str) -> str:
    return "right" if side == "left" else "left"


@dataclass
class RefereeConfig:
    net_x_m: float = 8.0
    serve_behind_line_m: float = 0.5  # saque começa atrás da linha de fundo (com folga de medida)
    serve_min_height_m: float = 1.8
    serve_min_speed_mps: float = 9.0  # componente em direção à rede
    touch_window_s: float = 0.30  # pontos usados para estimar cada toque
    touch_min_points: int = 5
    touch_max_rms_px: float = 3.0  # (1280 px)
    ground_touch_height_m: float = 0.2  # início de trecho mais baixo que isso = quique, não toque
    net_margin_m: float = 0.6  # toque a menos disso da rede: lado do toque incerto
    under_net_m: float = 0.3  # queda a menos disso da rede: lado da queda incerto
    no_ball_timeout_s: float = 1.5
    max_rally_s: float = 40.0
    dead_time_s: float = 6.0  # sem câmera 3D (sem detectar saque): espera após cada decisão
    unseen_touch_m: float = 1.5  # queda longe do previsto pelo último toque: houve toque não visto
    confirm_s: float = 0.45  # espera depois do contato para ver se a bola continuou em jogo
    continue_rise_m: float = 0.8  # subida (na imagem, convertida em metros) que prova bola em jogo
    drag: float = 0.036
    ref_width: float = 1280.0


@dataclass
class Touch:
    t: float
    pos: np.ndarray
    vel: np.ndarray
    rms: float
    n: int
    track_id: int
    serve: bool = False

    @property
    def side(self) -> str:
        return "left" if self.pos[0] < 8.0 else "right"

    def to_dict(self) -> dict[str, Any]:
        return {
            "t": round(self.t, 3),
            "pos": [round(float(v), 2) for v in self.pos],
            "vel": [round(float(v), 2) for v in self.vel],
            "side": self.side,
            "serve": self.serve,
            "fit_rms_px": round(self.rms, 2),
            "points": self.n,
        }


class RefereeEngine:
    def __init__(
        self,
        config: RefereeConfig | None = None,
        context_getter: Callable[[], dict[str, Any]] = dict,
    ) -> None:
        self.cfg = config or RefereeConfig()
        self._context_getter = context_getter
        self.event_sink: Callable[[dict[str, Any]], None] | None = None  # recebe TODOS os eventos (relatórios)
        self.cam: CameraModel | None = None
        self.cal: CourtCalibration | None = None
        self.k = 1.0
        self.reset()

    # ----------------------------------------------------------- configuração
    def configure(self, cal: CourtCalibration | None, width: int, height: int) -> None:
        self.k = max(0.25, width / self.cfg.ref_width)
        self.cal = cal.scaled_to(width, height) if cal else None
        self.cam = self.cal.camera() if self.cal else None

    def reset(self) -> None:
        self.state = "idle"  # idle (aguardando saque) | live (rali em jogo)
        self.rally: dict[str, Any] | None = None
        self.touches: deque[Touch] = deque(maxlen=40)
        self._done: set[tuple[int, int]] = set()
        self._last_ball_t = -math.inf
        self._last_decision_t = -math.inf
        self.decisions: deque[RefereeDecision] = deque(maxlen=50)
        self.log: deque[dict[str, Any]] = deque(maxlen=60)
        self.ignored = 0
        self.vetoed = 0
        self._pending: list[ContactEvent] = []
        self._seen: dict[tuple[int, int], tuple[float, float, float]] = {}  # pontos medidos recentes

    def _event(self, t: float, kind: str, text: str, **extra: Any) -> None:
        entry = {"t": round(t, 3), "kind": kind, "text": text, **extra}
        self.log.append(entry)
        if self.event_sink is not None:
            self.event_sink(entry)

    def start_rally(self, t: float, reason: str = "manual", serve: Touch | None = None) -> None:
        if self.state == "live" and self.rally is not None:
            self._event(t, "rally_end", "Rali anterior encerrado sem decisão (novo saque)")
        ctx = self._safe_context()
        expected = ctx.get("server_side")
        mismatch = bool(serve and expected and serve.side != expected)
        self.state = "live"
        self.rally = {
            "start_t": t,
            "reason": reason,
            "serve": serve.to_dict() if serve else None,
            "serve_side": serve.side if serve else None,
            "expected_server_side": expected,
            "serve_mismatch": mismatch,
            "touches": 1 if serve else 0,
        }
        self._last_ball_t = max(self._last_ball_t, t)
        if serve:
            text = f"Saque detectado (lado {SIDE_ADJ[serve.side]})"
            if mismatch:
                text += f": o placar diz que o saque é do lado {SIDE_ADJ[expected]}"
            self._event(t, "serve", text)
        else:
            self._event(t, "rally_start", "Rali iniciado pelo operador")

    def _safe_context(self) -> dict[str, Any]:
        try:
            return self._context_getter() or {}
        except Exception:  # noqa: BLE001 - contexto é opcional
            return {}

    # --------------------------------------------------------------- entrada
    def update(
        self,
        track: BallTrack | None,
        timestamp: float,
        finished: list[BallTrack] | None,
        contacts: list[ContactEvent],
    ) -> list[RefereeDecision]:
        for tr in [*(finished or []), *([track] if track is not None else [])]:
            self._touches_from(tr, final=tr is not track)
            seen = [p.t for p in tr.points[-5:] if p.measured]
            if seen:
                self._last_ball_t = max(self._last_ball_t, seen[-1])
            for p in tr.points[-40:]:
                if p.measured:
                    self._seen[(tr.track_id, p.seq)] = (p.t, p.raw[0], p.raw[1])
        if len(self._seen) > 600:
            self._seen = {k: v for k, v in self._seen.items() if v[0] >= timestamp - 3.0}

        self._pending += contacts
        out = []
        ready = sorted((c for c in self._pending if timestamp - c.timestamp >= self.cfg.confirm_s),
                       key=lambda e: e.timestamp)
        self._pending = [c for c in self._pending if c not in ready]
        for c in ready:
            rise = self._rise_after(c)
            if rise is not None and rise > self.cfg.continue_rise_m:
                self.vetoed += 1
                self.ignored += 1
                self._event(c.timestamp, "ignored",
                            f"Contato descartado: a bola subiu {rise:.1f} m logo depois (continuou em jogo)",
                            contact_id=c.id)
                continue
            d = self._decide(c, timestamp)
            if d is not None:
                out.append(d)
                self.decisions.append(d)

        if self.state == "live" and self.rally is not None:
            if timestamp - self._last_ball_t > self.cfg.no_ball_timeout_s:
                self._end_rally(timestamp, "Rali encerrado sem decisão: bola sumiu (revise o placar)")
            elif timestamp - self.rally["start_t"] > self.cfg.max_rally_s:
                self._end_rally(timestamp, "Rali encerrado sem decisão: tempo máximo")
        return out

    def _rise_after(self, c: ContactEvent) -> float | None:
        """Quanto a bola subiu (m) na janela logo depois do contato, pela imagem."""
        if self.cal is None:
            return None
        u0, v0 = c.image_point
        after = [v for (t, _, v) in self._seen.values() if c.timestamp + 0.03 < t <= c.timestamp + self.cfg.confirm_s]
        if not after:
            return None  # bola escondida ou parada: nada contra o contato
        try:
            mpp = self.cal.meters_per_pixel_at((u0, v0))
        except Exception:  # noqa: BLE001 - ponto fora do alcance da homografia
            return None
        return max(0.0, (v0 - min(after)) * mpp)

    def _predicted_landing(self, touch: Touch) -> tuple[float, float] | None:
        """Onde a bola cairia seguindo só a física desde o toque (sem outro toque)."""
        ts = np.arange(0.0, 3.0, 0.01)
        pos, _ = integrate_drag(np.asarray(touch.pos, float), np.asarray(touch.vel, float), ts, self.cfg.drag)
        below = np.nonzero(pos[:, 2] <= 0.105)[0]
        if len(below) == 0:
            return None
        q = pos[below[0]]
        return float(q[0]), float(q[1])

    def _end_rally(self, t: float, text: str) -> None:
        self.state = "idle"
        self.rally = None
        self._event(t, "rally_end", text)

    # ---------------------------------------------------------------- toques
    def _touches_from(self, track: BallTrack, final: bool) -> None:
        cfg = self.cfg
        pts = track.points
        starts = [i for i, p in enumerate(pts) if p.measured and (i == 0 or p.maneuver)]
        for j, s in enumerate(starts):
            key = (track.track_id, pts[s].seq)
            if key in self._done:
                continue
            end = starts[j + 1] if j + 1 < len(starts) else len(pts)
            t0 = pts[s].t
            seg = [p for p in pts[s:end] if p.measured and p.t <= t0 + cfg.touch_window_s]
            closed = j + 1 < len(starts) or final or pts[-1].t - t0 > cfg.touch_window_s
            if not closed:
                continue
            self._done.add(key)
            if self.cam is None or len(seg) < cfg.touch_min_points:
                continue
            ts = np.array([p.t for p in seg])
            uv = np.array([p.raw for p in seg])
            try:
                p0, v0, rms = fit_ballistic_drag(self.cam, ts, uv, cfg.drag)
            except (ValueError, np.linalg.LinAlgError):
                continue
            if rms > cfg.touch_max_rms_px * self.k:
                continue
            dts = np.diff(ts)
            half = 0.5 * float(np.median(dts)) if len(dts) else 0.0
            pos = p0 - v0 * half  # instante do toque: entre o último quadro antes e o primeiro depois
            if not (-1.0 <= pos[2] <= 6.0):
                continue
            if pos[2] < cfg.ground_touch_height_m:
                continue  # quique na areia, não toque de jogador
            touch = Touch(float(t0 - half), pos, v0, float(rms), len(seg), track.track_id)
            touch.serve = self._is_serve(touch)
            self.touches.append(touch)
            if touch.serve:
                self.start_rally(touch.t, "saque", touch)
            elif self.state == "live" and self.rally is not None and touch.t >= self.rally["start_t"]:
                self.rally["touches"] += 1

    def _is_serve(self, t: Touch) -> bool:
        cfg = self.cfg
        L = self.cal.length if self.cal else 16.0
        x, _, z = t.pos
        behind = x < cfg.serve_behind_line_m or x > L - cfg.serve_behind_line_m
        toward_net = t.vel[0] if x < cfg.net_x_m else -t.vel[0]
        return bool(behind and z >= cfg.serve_min_height_m and toward_net >= cfg.serve_min_speed_mps)

    def _last_touch(self, t: float) -> Touch | None:
        start = self.rally["start_t"] - 0.05 if self.rally else -math.inf
        cands = [x for x in self.touches if start <= x.t < t - 0.03]
        return cands[-1] if cands else None

    # --------------------------------------------------------------- decisão
    def _decide(self, c: ContactEvent, now: float) -> RefereeDecision | None:
        cfg = self.cfg
        cp = c.evidence.get("court_point")
        call_info = c.evidence.get("call") or {}
        call = call_info.get("call")
        if cp is None or call not in ("in", "out"):
            self.ignored += 1
            self._event(c.timestamp, "ignored", "Contato ignorado: quadra não calibrada", contact_id=c.id)
            return None
        factors: dict[str, float] = {}
        if self.cam is not None:
            live = self.state == "live" and self.rally is not None and c.timestamp >= self.rally["start_t"]
            if not live:
                self.ignored += 1
                self._event(c.timestamp, "ignored", "Contato ignorado: fora de rali (aguardando saque)",
                            contact_id=c.id)
                return None
        else:
            # sem câmera 3D não há como reconhecer o saque: só um intervalo após cada decisão
            if c.timestamp - self._last_decision_t < cfg.dead_time_s:
                self.ignored += 1
                self._event(c.timestamp, "ignored", "Contato ignorado: logo após a última decisão",
                            contact_id=c.id)
                return None
            factors["sem-camera-3d"] = 0.7

        x, y = float(cp[0]), float(cp[1])
        if call_info.get("near_line"):
            # bola colada na linha (dentro da margem de erro): dentro/fora é decisão humana
            factors["perto-da-linha"] = 0.6
        land_side = "left" if x < cfg.net_x_m else "right"
        touch = None
        touch_extra: dict[str, Any] = {}
        if call == "in":
            loser: str | None = land_side
            if abs(x - cfg.net_x_m) < cfg.under_net_m:
                factors["lado-da-queda"] = 0.6
            reason = f"Bola dentro na quadra da {SIDE_NAME[land_side]}"
        else:
            touch = self._last_touch(c.timestamp) if self.cam is not None else None
            if touch is None:
                loser = None
                reason = "Bola fora; último toque não identificado"
            else:
                loser = touch.side
                quem = "saque" if touch.serve else "último toque"
                reason = f"Bola fora; {quem} da equipe da {SIDE_NAME[touch.side]}"
                margin = abs(float(touch.pos[0]) - cfg.net_x_m)
                if margin < cfg.net_margin_m:
                    factors["lado-do-toque"] = round(0.5 + 0.5 * margin / cfg.net_margin_m, 3)
                predicted = self._predicted_landing(touch)
                if predicted is not None:
                    miss = math.hypot(predicted[0] - x, predicted[1] - y)
                    touch_extra = {"predicted_landing": [round(predicted[0], 2), round(predicted[1], 2)],
                                   "landing_miss_m": round(miss, 2)}
                    travel = math.hypot(predicted[0] - float(touch.pos[0]), predicted[1] - float(touch.pos[1]))
                    if miss > max(cfg.unseen_touch_m, 0.12 * travel):
                        # a bola não caiu onde o último toque mandava: desvio (bloqueio que raspou,
                        # rede, antena) que o rastreador não viu
                        factors["toque-nao-visto"] = 0.4
                        reason += " (a trajetória indica um toque que o sistema não viu: bloqueio?)"
        if self.rally and self.rally.get("serve_mismatch"):
            factors["saque-x-placar"] = 0.5
        conf = c.confidence
        for v in factors.values():
            conf *= v
        winner = other_side(loser) if loser else None
        touch_info = touch.to_dict() if touch else None
        if touch_info is not None:
            touch_info.update(touch_extra)
        rally = dict(self.rally) if self.rally else None
        d = RefereeDecision(
            id=f"d-{c.id}",
            contact_id=c.id,
            timestamp=c.timestamp,
            call=call,
            court_point=(x, y),
            winner_side=winner,
            confidence=round(max(0.0, min(1.0, conf)), 3),
            reason=reason,
            factors=factors,
            evidence={
                "contact_confidence": c.confidence,
                "landing_side": land_side,
                "distance_to_boundary": call_info.get("distance_to_boundary"),
                "near_line": bool(call_info.get("near_line")),
                "uncertainty_m": c.evidence.get("uncertainty_m"),
                "last_touch": touch_info,
                "rally": rally,
                "decided_after_s": round(now - c.timestamp, 3),
            },
        )
        self._last_decision_t = c.timestamp
        self.state = "idle"
        self.rally = None
        side_txt = f"lado {SIDE_ADJ[winner]}" if winner else "lado indefinido"
        self._event(c.timestamp, "decision", f"{reason} → ponto para o {side_txt}", decision_id=d.id)
        return d

    # ---------------------------------------------------------------- leitura
    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "camera_3d": self.cam is not None,
            "serve_detection": self.cam is not None,
            "rally": self.rally,
            "touches": len(self.touches),
            "ignored_contacts": self.ignored,
            "vetoed_contacts": self.vetoed,
            "pending_contacts": len(self._pending),
            "last_decision": self.decisions[-1].to_dict() if self.decisions else None,
            "log": list(self.log)[-12:],
        }
