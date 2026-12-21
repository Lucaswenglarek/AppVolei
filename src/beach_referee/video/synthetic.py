"""Cena sintética de vôlei de praia vista da lateral (câmera pinhole real).

Serve para desenvolver e testar sem câmera física e, principalmente, para
MEDIR: cada quadro traz o gabarito exato (posição 3D da bola, toques dos
jogadores e contatos com a areia).

Física: gravidade + arrasto do ar (bola de praia: ~8 m/s² de desaceleração a
15 m/s). Os ralis são roteirizados: saque, recepção, levantamento, ataque e,
em alguns, defesas rentes à areia (a bola desce até ~35 cm e sobe de novo:
NÃO é contato com o chão). Na areia a bola quica pouco (restituição 0,2),
desliza e para. Depois fica parada um instante e é recolhida.

Câmera: lateral, 4,5 m de altura, 10 m da lateral próxima, mirando o centro
da quadra (`camera`). Os cantos da quadra na imagem (`ground_truth_corners`)
são exatos.

Sem perturbações, a cena é fácil: fundo uniforme, luz constante e bola de cor
contrastante. É um teto de desempenho, não uma promessa para a quadra real.

Perturbações (Fase 5, teste de estresse; `SyntheticSource(stress=...)`), cada uma
ligada separadamente para ver qual delas quebra o sistema:

    low_contrast      bola clara, quase da cor da areia, e céu claro
    lighting          exposição variando (nuvens) e sombra de nuvem passando
    glare             sol de frente: véu claro, menos contraste, mancha estourada
    motion_blur       bola borrada pelo movimento (exposição de meio quadro)
    compression       ruído de sensor + compressão JPEG forte (câmera barata/Wi-Fi)
    duplicate_frames  3% dos quadros repetidos (codificador que não acompanha)
    shake             tripé tremendo com o vento (a calibração fica fixa)
    distractors       pessoas andando atrás da quadra e outra bola na quadra vizinha
    hard_play         3 ralis difíceis: saque por baixo, bloqueio que só raspa e
                      saque viagem com efeito (força de Magnus)

Ainda fora: areia levantada, rede balançando, distorção de lente, chuva.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import cv2
import numpy as np

from beach_referee.court.camera import CameraModel
from beach_referee.court.geometry import compute_homography
from beach_referee.court.model import classify_court_point
from beach_referee.video.base import VideoSource

L, W = 16.0, 8.0
BALL_RADIUS_M = 0.105
GRAVITY = 9.81
DRAG_K = 0.036  # 1/m: ½ ρ Cd A / m para a bola de praia
RESTITUTION = 0.2  # areia absorve quase todo o impacto vertical
GROUND_FRICTION = 0.45  # fração da velocidade horizontal que sobra no quique
SLIDE_DECEL = 5.0  # m/s² ao deslizar/rolar na areia
REST_S = 1.6  # bola parada na areia antes de ser recolhida
PICKUP_S = 0.4  # bola na mão de quem recolhe (não aparece)
THROW_REST_S = 1.0  # bola devolvida parada perto do sacador
GAP_S = 0.6  # sacador pega a bola e se prepara
SIM_DT = 1.0 / 1000

# Câmera padrão (proporções para qualquer resolução 16:9)
CAMERA_CENTER = (8.0, -10.0, 4.5)
CAMERA_TARGET = (8.0, 4.0, 1.6)
FOCAL_PER_WIDTH = 0.594

# Ralis: (jogador, ponto do toque x, y, z, tempo de voo até o próximo).
# A última entrada de cada rali é a queda: ("ground", x, y, tempo de voo).
# Jogadores: A1/A2 à esquerda (x < 8), B1/B2 à direita.
RALLIES: list[list[tuple]] = [
    [("A1", -1.0, 2.5, 2.8, 1.35), ("B1", 12.5, 2.8, 0.9, 1.3), ("B2", 9.3, 4.2, 2.4, 1.1),
     ("B1", 10.0, 2.0, 3.0, 0.75), ("ground", 3.0, 6.0)],
    [("B2", 17.0, 5.5, 2.8, 1.35), ("A2", 3.5, 5.5, 0.9, 1.3), ("A1", 6.8, 4.0, 2.4, 1.1),
     ("A2", 6.0, 6.0, 3.0, 0.7), ("B2", 12.0, 5.0, 0.35, 1.4), ("B1", 10.5, 4.5, 3.2, 1.6),
     ("ground", -0.6, 3.0)],
    [("A2", -1.0, 6.0, 2.8, 1.5), ("ground", 15.97, 3.0)],
    [("B1", 17.0, 1.5, 2.8, 1.35), ("A1", 4.0, 2.0, 0.9, 1.3), ("A2", 6.8, 4.0, 2.4, 1.1),
     ("A1", 6.5, 2.5, 3.0, 0.7), ("ground", 13.0, -0.35)],
    [("A1", -1.0, 2.0, 2.8, 1.35), ("B2", 12.5, 5.5, 0.9, 1.3), ("B1", 9.3, 4.0, 2.4, 1.1),
     ("B2", 9.8, 6.0, 3.0, 0.8), ("ground", 4.5, 8.02)],
    [("B2", 17.0, 6.5, 2.8, 1.4), ("A2", 3.0, 5.5, 0.35, 1.5), ("A1", 6.5, 4.5, 3.0, 0.8),
     ("ground", 14.0, 6.5)],
]

# Ralis difíceis (stress "hard_play"). Sexto item opcional de um toque: opções.
#   spin: efeito (Magnus, 1/s); light: toque leve (bloqueio que só raspa);
#   underhand: saque por baixo (baixo e lento).
HARD_RALLIES: list[list[tuple]] = [
    [("A2", -0.8, 4.0, 0.9, 2.0, {"underhand": True}), ("ground", 11.5, 5.0)],
    [("B1", 17.0, 2.5, 2.8, 1.35), ("A1", 4.0, 3.0, 0.9, 1.3), ("A2", 6.8, 4.0, 2.4, 1.1),
     ("A1", 6.6, 3.5, 3.0, 0.15), ("B2", 8.3, 3.6, 2.75, 0.75, {"light": True}), ("ground", 17.0, 4.3)],
    [("B2", 17.2, 5.0, 3.1, 0.95, {"spin": 0.25}), ("ground", 3.0, 3.5)],
]

STRESS_OPTIONS: dict[str, str] = {
    "low_contrast": "Bola quase da cor da areia",
    "lighting": "Luz variando (nuvens)",
    "glare": "Sol de frente (contraluz)",
    "motion_blur": "Bola borrada pelo movimento",
    "compression": "Ruído + compressão forte",
    "duplicate_frames": "Quadros repetidos",
    "shake": "Câmera tremendo (vento)",
    "distractors": "Pessoas e outra bola ao fundo",
    "hard_play": "Jogadas difíceis",
}


def parse_stress(value) -> frozenset[str]:
    """'lighting,shake', 'all' ou lista → conjunto validado."""
    if not value:
        return frozenset()
    items = value.split(",") if isinstance(value, str) else list(value)
    items = [i.strip() for i in items if i and i.strip()]
    if "all" in items:
        return frozenset(STRESS_OPTIONS)
    bad = [i for i in items if i not in STRESS_OPTIONS]
    if bad:
        raise ValueError(f"Perturbação desconhecida: {', '.join(bad)} (opções: {', '.join(STRESS_OPTIONS)}, all)")
    return frozenset(items)


HOME = {"A1": (4.0, 2.2), "A2": (4.5, 5.8), "B1": (12.0, 2.2), "B2": (11.5, 5.8)}
TEAM = {"A1": "A", "A2": "A", "B1": "B", "B2": "B"}


@dataclass
class _Timeline:
    t: np.ndarray  # (N,) s
    pos: np.ndarray  # (N, 3) centro da bola (m); NaN = sem bola
    phase: list[str]  # por amostra: flight | ground | rest | none
    events: list[dict]  # toques e contatos (gabarito)
    period: float
    players: dict[str, list[tuple[float, float, float]]]  # (t, x, y) quadros-chave


def _accel(v: np.ndarray) -> np.ndarray:
    return np.array([0.0, 0.0, -GRAVITY]) - DRAG_K * np.linalg.norm(v) * v


def _simulate(p0: np.ndarray, v0: np.ndarray, duration: float, spin: float = 0.0) -> list[np.ndarray]:
    # floats puros: ~20x mais rápido que operar com vetores NumPy de 3 elementos
    x, y, z = (float(c) for c in p0)
    vx, vy, vz = (float(c) for c in v0)
    dt, k, g = SIM_DT, DRAG_K, GRAVITY
    out = [(x, y, z)]
    if spin:
        # Efeito por cima (topspin): Magnus = spin · (eixo × v), eixo = z × v_horizontal.
        # Fechado: (vx·vz/|vh|, vy·vz/|vh|, −|vh|) · spin. A bola "mergulha".
        for _ in range(int(round(duration / dt))):
            s = math.sqrt(vx * vx + vy * vy + vz * vz)
            vh = max(1e-6, math.hypot(vx, vy))
            ax = -k * s * vx + spin * vx * vz / vh
            ay = -k * s * vy + spin * vy * vz / vh
            az = -g - k * s * vz - spin * vh
            vx, vy, vz = vx + dt * ax, vy + dt * ay, vz + dt * az
            x, y, z = x + dt * vx, y + dt * vy, z + dt * vz
            out.append((x, y, z))
        return [np.array(p) for p in out]
    for _ in range(int(round(duration / dt))):
        s = math.sqrt(vx * vx + vy * vy + vz * vz)
        mx, my, mz = vx - 0.5 * dt * k * s * vx, vy - 0.5 * dt * k * s * vy, vz - 0.5 * dt * (g + k * s * vz)
        x, y, z = x + dt * mx, y + dt * my, z + dt * mz
        sm = math.sqrt(mx * mx + my * my + mz * mz)
        vx, vy, vz = vx - dt * k * sm * mx, vy - dt * k * sm * my, vz - dt * (g + k * sm * mz)
        out.append((x, y, z))
    return [np.array(p) for p in out]


def _shoot(p0: np.ndarray, p1: np.ndarray, duration: float, spin: float = 0.0) -> np.ndarray:
    """Velocidade inicial que leva de p0 a p1 em `duration`, com arrasto (tiro)."""
    v0 = (p1 - p0) / duration - 0.5 * np.array([0.0, 0.0, -GRAVITY]) * duration
    for _ in range(12):
        end = _simulate(p0, v0, duration, spin)[-1]
        v0 = v0 + (p1 - end) / duration
    return v0


def _build_timeline(rallies: list[list[tuple]] = RALLIES) -> _Timeline:
    ts: list[float] = []
    ps: list[np.ndarray] = []
    phase: list[str] = []
    events: list[dict] = []
    players: dict[str, list[tuple[float, float, float]]] = {k: [] for k in HOME}
    t = 0.0
    nan = np.array([np.nan] * 3)

    def emit(points, ph, step_t=SIM_DT):
        nonlocal t
        for p in points:
            ts.append(t)
            ps.append(p)
            phase.append(ph)
            t += step_t
        t -= step_t  # o último ponto é o primeiro do próximo trecho

    def land(last: np.ndarray, v: np.ndarray, extra: dict) -> np.ndarray:
        """Quiques baixos e deslizamento até parar. Devolve onde a bola parou."""
        nonlocal t
        p = last.copy()
        p[2] = BALL_RADIUS_M
        first = True
        while True:
            events.append({"type": "ground", "t": t - SIM_DT, "x": float(p[0]), "y": float(p[1]),
                           "first": first, "speed": float(np.linalg.norm(v)), **(extra if first else {})})
            first = False
            v = np.array([v[0] * GROUND_FRICTION, v[1] * GROUND_FRICTION, -v[2] * RESTITUTION])
            if v[2] < 0.6:
                break
            hop: list[np.ndarray] = []
            pp, vv = p.copy(), v.copy()
            while True:
                vv = vv + SIM_DT * _accel(vv)
                pp = pp + SIM_DT * vv
                if pp[2] <= BALL_RADIUS_M:
                    break
                hop.append(pp.copy())
            emit(hop, "ground")
            t += SIM_DT
            p = pp.copy()
            p[2] = BALL_RADIUS_M
            v = vv
        vh = np.array([v[0], v[1]])
        slide = []
        while np.linalg.norm(vh) > 0.02:
            sp = np.linalg.norm(vh)
            vh = vh * max(0.0, sp - SLIDE_DECEL * SIM_DT) / sp
            p = p + SIM_DT * np.array([vh[0], vh[1], 0.0])
            slide.append(p.copy())
        emit(slide or [p.copy()], "ground")
        t += SIM_DT
        return p

    for ri, rally in enumerate(rallies):
        r_start = t
        for k, (hx, hy) in HOME.items():
            players[k].append((r_start, hx, hy))
        hits = [h for h in rally if h[0] != "ground"]
        landing = rally[-1]
        # trajetória por trechos entre toques
        for i, h in enumerate(hits):
            who, x, y, z, flight = h[:5]
            opts = h[5] if len(h) > 5 else {}
            p0 = np.array([x, y, z])
            nxt = hits[i + 1] if i + 1 < len(hits) else None
            p1 = np.array(nxt[1:4]) if nxt else np.array([landing[1], landing[2], BALL_RADIUS_M])
            events.append({"type": "hit", "t": t, "player": who, "x": x, "y": y, "z": z, **opts})
            # jogador chega ao toque ao lado da bola (não na frente dela)
            direction = 1.0 if (p1[0] - x) >= 0 else -1.0
            players[who].append((t, x - 0.45 * direction, y))
            spin = float(opts.get("spin", 0.0))
            v0 = _shoot(p0, p1, flight, spin)
            seg = _simulate(p0, v0, flight, spin)
            emit(seg, "flight")
            t += SIM_DT
        # contato com a areia (fim do rali) e gabarito da decisão
        landing_side = "left" if landing[1] < L / 2 else "right"
        last_team = TEAM[hits[-1][0]]
        call = classify_court_point(landing[1], landing[2], L, W).call.value
        loser = landing_side if call == "in" else ("left" if last_team == "A" else "right")
        truth = {"rally": ri, "call": call, "hard": bool(rally in HARD_RALLIES), "winner_side": "right" if loser == "left" else "left",
                 "last_team": last_team}
        p = land(ps[-1], (ps[-1] - ps[-2]) / SIM_DT, truth)
        emit([p.copy()] * int(REST_S / SIM_DT), "rest")
        t += SIM_DT
        emit([nan] * int(PICKUP_S / SIM_DT), "none")
        t += SIM_DT
        # bola devolvida ao próximo sacador: cai na areia FORA de rali (não é ponto)
        srv = rallies[(ri + 1) % len(rallies)][0]
        target = np.array([srv[1] + (0.9 if srv[1] < L / 2 else -0.9), srv[2] + 0.5, BALL_RADIUS_M])
        p0 = np.array([p[0], p[1], 1.6])
        flight = max(0.9, float(np.linalg.norm(target[:2] - p0[:2])) / 8.5)
        events.append({"type": "throw", "t": t, "x": float(p0[0]), "y": float(p0[1]), "z": 1.6})
        seg = _simulate(p0, _shoot(p0, target, flight), flight)
        emit(seg, "flight")
        t += SIM_DT
        p = land(ps[-1], (ps[-1] - ps[-2]) / SIM_DT, {"throw": True})
        emit([p.copy()] * int(THROW_REST_S / SIM_DT), "rest")
        t += SIM_DT
        emit([nan] * int(GAP_S / SIM_DT), "none")
        t += SIM_DT
        for k, (hx, hy) in HOME.items():
            players[k].append((t, hx, hy))

    return _Timeline(np.asarray(ts), np.asarray(ps), phase, events, t, players)


_TIMELINES: dict[bool, _Timeline] = {}


def timeline(hard_play: bool = False) -> _Timeline:
    if hard_play not in _TIMELINES:
        _TIMELINES[hard_play] = _build_timeline(RALLIES + HARD_RALLIES if hard_play else RALLIES)
    return _TIMELINES[hard_play]


class SyntheticSource(VideoSource):
    is_live = False

    def __init__(
        self,
        width: int = 1280,
        height: int = 720,
        fps: float = 30,
        seed: int = 0,
        players: bool = True,
        stress=None,
    ) -> None:
        self.stress = parse_stress(stress)
        self._stress_rng = np.random.default_rng(seed + 1)
        self._prev: tuple[np.ndarray, dict] | None = None
        self.with_players = players
        self.last_truth: dict = {}
        self.width = int(width or 1280)
        self.height = int(height or 720)
        self.fps = float(fps or 30)
        self._frame_idx = 0
        self._rng = np.random.default_rng(seed)
        self.timeline = timeline("hard_play" in self.stress)
        self.period = self.timeline.period
        w, h = self.width, self.height
        self.camera = CameraModel.look_at(CAMERA_CENTER, CAMERA_TARGET, FOCAL_PER_WIDTH * w, (w, h))
        corners = self.camera.project([(0, 0, 0), (L, 0, 0), (L, W, 0), (0, W, 0)])
        self.ground_truth_corners = [(float(u), float(v)) for u, v in corners]
        self.H_court_to_img = compute_homography(
            [(0, 0), (L, 0), (L, W), (0, W)], self.ground_truth_corners
        )
        self._background = self._render_background()
        self._glare = self._render_glare() if "glare" in self.stress else None
        self._cloud = self._render_cloud() if "lighting" in self.stress else None
        self._noise: tuple[np.ndarray, np.ndarray] | None = None

    # --------------------------------------------------------------- gabarito
    def ball_state(self, t: float) -> tuple[float, float, float] | None:
        """Centro da bola (x, y, z) em metros no instante t, ou None sem bola."""
        tl = self.timeline
        tau = t % self.period
        i = int(np.searchsorted(tl.t, tau))
        i = min(max(i, 1), len(tl.t) - 1)
        a, b = tl.pos[i - 1], tl.pos[i]
        if np.isnan(a).any() or np.isnan(b).any():
            return None
        f = (tau - tl.t[i - 1]) / max(1e-9, tl.t[i] - tl.t[i - 1])
        p = a + (b - a) * min(1.0, max(0.0, f))
        return float(p[0]), float(p[1]), float(p[2])

    def phase(self, t: float) -> str:
        tl = self.timeline
        i = min(int(np.searchsorted(tl.t, t % self.period)), len(tl.t) - 1)
        return tl.phase[i]

    def ball_image(self, t: float) -> tuple[float, float, float] | None:
        """Centro (u, v) e raio da bola em pixels no instante t."""
        st = self.ball_state(t)
        if st is None:
            return None
        u, v = self.camera.project_point(*st)
        return u, v, max(2.0, self.camera.radius_px(*st, BALL_RADIUS_M))

    def events_between(self, t0: float, t1: float, kind: str | None = None) -> list[dict]:
        """Eventos do gabarito com t em [t0, t1), repetindo o roteiro em ciclos."""
        out = []
        k0, k1 = int(math.floor(t0 / self.period)), int(math.floor(t1 / self.period))
        for k in range(k0, k1 + 1):
            for e in self.timeline.events:
                te = e["t"] + k * self.period
                if t0 <= te < t1 and (kind is None or e["type"] == kind):
                    out.append({**e, "t": te, "cycle": k})
        return out

    def players(self, t: float) -> list[tuple[float, float, str]]:
        """Posições (x, y) dos 4 jogadores e a equipe de cada um."""
        if not self.with_players:
            return []
        tau = t % self.period
        out = []
        for name, keys in self.timeline.players.items():
            ks = sorted(keys)
            x, y = ks[0][1], ks[0][2]
            for (ta, xa, ya), (tb, xb, yb) in zip(ks, ks[1:], strict=False):
                if ta <= tau <= tb:
                    f = (tau - ta) / max(1e-6, tb - ta)
                    f = f * f * (3 - 2 * f)  # aceleração suave
                    x, y = xa + (xb - xa) * f, ya + (yb - ya) * f
                    break
                if tau > tb:
                    x, y = xb, yb
            # pequeno balanço para não ficarem estáticos (MOG2 os absorveria)
            x += 0.08 * math.sin(2.1 * t + len(name))
            out.append((x, y, TEAM[name]))
        return out

    # --------------------------------------------------------------- render
    def _p(self, x: float, y: float, z: float = 0.0) -> tuple[int, int]:
        u, v = self.camera.project_point(x, y, z)
        return int(round(u)), int(round(v))

    def _scale_at(self, x: float, y: float, z: float = 0.0) -> float:
        """Pixels por metro na posição dada."""
        return self.camera.focal / max(1e-6, self.camera.depth(x, y, z))

    def _render_background(self) -> np.ndarray:
        h, w = self.height, self.width
        cam = self.camera
        horizon = int(np.clip(cam.project_point(8.0, 2000.0, float(cam.center[2]))[1], 0, h - 1))
        img = np.zeros((h, w, 3), np.uint8)
        if horizon > 0:
            sky = np.linspace(235, 195, horizon).astype(np.uint8)
            tint = (0.97, 0.95) if "low_contrast" in self.stress else (0.85, 0.6)  # céu claro e branco
            img[:horizon, :, 0] = sky[:, None]
            img[:horizon, :, 1] = (sky[:, None] * tint[0]).astype(np.uint8)
            img[:horizon, :, 2] = (sky[:, None] * tint[1]).astype(np.uint8)
        img[horizon:] = np.array([150, 200, 228], np.uint8)
        noise = self._rng.integers(-12, 12, (h - horizon, w, 1), dtype=np.int16)
        img[horizon:] = np.clip(img[horizon:].astype(np.int16) + noise, 0, 255).astype(np.uint8)
        # linhas (5 cm) desenhadas como polígonos projetados: espessura correta em perspectiva
        line_c = (70, 40, 200)
        lw = 0.05
        for (x0, y0, x1, y1) in [(0, 0, L, lw), (0, W - lw, L, W), (0, 0, lw, W), (L - lw, 0, L, W)]:
            poly = np.array([self._p(x0, y0), self._p(x1, y0), self._p(x1, y1), self._p(x0, y1)], np.int32)
            cv2.fillPoly(img, [poly], line_c, cv2.LINE_AA)
            cv2.polylines(img, [poly], True, line_c, 1, cv2.LINE_AA)
        # rede: postes e faixa superior (altura masculina 2,43 m)
        for yy in (-0.8, W + 0.8):
            base, top = self._p(L / 2, yy, 0.0), self._p(L / 2, yy, 2.55)
            cv2.line(img, base, top, (90, 90, 90), max(2, int(0.06 * self._scale_at(L / 2, yy))), cv2.LINE_AA)
        top1, top2 = self._p(L / 2, -0.8, 2.43), self._p(L / 2, W + 0.8, 2.43)
        bot1, bot2 = self._p(L / 2, -0.8, 1.43), self._p(L / 2, W + 0.8, 1.43)
        overlay = img.copy()
        cv2.fillPoly(overlay, [np.array([top1, top2, bot2, bot1], np.int32)], (40, 40, 40))
        img = cv2.addWeighted(overlay, 0.35, img, 0.65, 0)
        cv2.line(img, top1, top2, (245, 245, 245), 3, cv2.LINE_AA)
        return img

    def _draw_player(self, img: np.ndarray, x: float, y: float, team: str) -> tuple[int, int, int, int]:
        s = self._scale_at(x, y)
        u, v = self._p(x, y, 0.0)
        _, v_hip = self._p(x, y, 0.9)
        _, v_sh = self._p(x, y, 1.58)
        _, v_head = self._p(x, y, 1.70)
        shirts = {"A": (60, 60, 200), "B": (190, 120, 40), "C": (120, 160, 120)}
        skin, shirt = (110, 150, 205), shirts.get(team, (120, 160, 120))
        hw_leg, hw_torso = int(0.17 * s), int(0.23 * s)
        cv2.rectangle(img, (u - hw_leg, v_hip), (u + hw_leg, v), skin, -1)
        cv2.rectangle(img, (u - hw_torso, v_sh), (u + hw_torso, v_hip), shirt, -1)
        cv2.circle(img, (u, v_head), max(2, int(0.12 * s)), skin, -1, cv2.LINE_AA)
        return u - hw_torso, int(v_head - 0.12 * s), u + hw_torso, v

    # ------------------------------------------------------------ interface
    def open(self) -> None:
        self._frame_idx = 0
        self._t_open = time.monotonic()

    def read(self) -> np.ndarray | None:
        t = self._frame_idx / self.fps
        seq = self._frame_idx
        self._frame_idx += 1
        if "duplicate_frames" in self.stress and self._prev is not None and self._stress_rng.random() < 0.03:
            # o codificador repetiu o quadro anterior: a bola "para" um quadro
            img, truth = self._prev
            self.last_truth = {**truth, "t": t, "seq": seq, "duplicate": True}
            return img.copy()
        img = self._background.copy()
        if "distractors" in self.stress:
            self._draw_distractors(img, t)
        st = self.ball_state(t)
        # Desenha do mais distante (y maior) para o mais próximo: oclusões reais.
        items: list[tuple[float, str, tuple]] = [(py, "player", (px, py, team)) for px, py, team in self.players(t)]
        if st is not None:
            items.append((st[1], "ball", st))
        items.sort(key=lambda it: -it[0])
        ball_px = self.ball_image(t)
        visible = ball_px is not None
        ball_drawn = False
        for _, kind, data in items:
            if kind == "player":
                x0, y0, x1, y1 = self._draw_player(img, *data)
                if ball_drawn and ball_px and x0 <= ball_px[0] <= x1 and y0 <= ball_px[1] <= y1:
                    visible = False
            else:
                img = self._draw_ball(img, t, data, ball_px)
                ball_drawn = True
        self.last_truth = {
            "t": t,
            "seq": seq,
            "ball": ball_px,
            "visible": visible,
            "court": st,
            "phase": self.phase(t),
        }
        cv2.putText(img, "SIMULACAO - sem camera", (16, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (255, 255, 255), 2, cv2.LINE_AA)
        if self.stress:
            img = self._post(img, t)
        if "duplicate_frames" in self.stress:
            self._prev = (img, dict(self.last_truth))
        return img

    # ------------------------------------------------------------ perturbações
    def _post(self, img: np.ndarray, t: float) -> np.ndarray:
        h, w = img.shape[:2]
        k = w / 1280.0
        if self._cloud is not None:
            # exposição variando devagar + sombra de nuvem atravessando a imagem
            gain = 1.0 + 0.18 * math.sin(2 * math.pi * t / 9.0) + 0.07 * math.sin(2 * math.pi * t / 2.3)
            cw = self._cloud.shape[1]
            off = int((t * 0.09 * w) % (cw - w))
            mask = np.ascontiguousarray(self._cloud[:, off:off + w])
            img = cv2.multiply(img, mask, scale=gain / 200.0)
        if self._glare is not None:
            flick = 1.0 + 0.05 * math.sin(7.0 * t)
            img = cv2.addWeighted(img, 0.72, self._glare, flick, 0)
        if "shake" in self.stress:
            # tripé no vento: oscilação lenta + rajadas
            dx = k * (1.6 * math.sin(2 * math.pi * 0.7 * t) + 0.8 * math.sin(2 * math.pi * 3.1 * t + 1.0))
            dy = k * (1.0 * math.sin(2 * math.pi * 0.9 * t + 0.5) + 0.5 * math.sin(2 * math.pi * 4.3 * t))
            ang = 0.08 * math.sin(2 * math.pi * 0.5 * t)  # graus
            m = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
            m[0, 2] += dx
            m[1, 2] += dy
            img = cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
            b = self.last_truth.get("ball")
            if b is not None:
                u, v = m @ np.array([b[0], b[1], 1.0])
                self.last_truth["ball"] = (float(u), float(v), b[2])
        if "compression" in self.stress:
            if self._noise is None:
                bank = self._stress_rng.normal(0, 4.0, (2 * h, 2 * w, 3))
                self._noise = (np.clip(bank, 0, 255).astype(np.uint8), np.clip(-bank, 0, 255).astype(np.uint8))
            oy, ox = int(self._stress_rng.integers(0, h)), int(self._stress_rng.integers(0, w))
            pos = np.ascontiguousarray(self._noise[0][oy:oy + h, ox:ox + w])
            neg = np.ascontiguousarray(self._noise[1][oy:oy + h, ox:ox + w])
            img = cv2.subtract(cv2.add(img, pos), neg)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 30])
            if ok:
                img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        return img

    def _render_glare(self) -> np.ndarray:
        h, w = self.height, self.width
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        cx, cy = 0.82 * w, 0.02 * h  # sol no alto, à direita
        d = np.hypot(xx - cx, yy - cy) / w
        veil = 60.0 + 200.0 * np.exp(-((d / 0.16) ** 2)) + 40.0 * np.exp(-((d / 0.5) ** 2))
        return np.repeat(np.clip(veil, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2)

    def _render_cloud(self) -> np.ndarray:
        h, w = self.height, self.width
        cw = 3 * w
        yy, xx = np.mgrid[0:h, 0:cw].astype(np.float32)
        mask = np.ones((h, cw), np.float32)
        for cx, cy, rx, ry in [(0.9 * w, 0.75 * h, 0.35 * w, 0.4 * h), (1.9 * w, 0.6 * h, 0.5 * w, 0.5 * h)]:
            mask -= 0.32 * np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2))
        # uint8 com 1,0 = 200 (cv2.multiply com scale): rápido e sem conversões
        return np.repeat(np.clip(mask * 200, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2)

    def _draw_distractors(self, img: np.ndarray, t: float) -> None:
        # pessoas andando atrás da quadra (fora dela) e uma bola na quadra vizinha, ao fundo
        for i, (y0, speed, phase) in enumerate([(10.5, 1.2, 0.0), (12.0, -0.9, 7.0), (13.5, 1.5, 3.0)]):
            span = 30.0
            x = -7.0 + ((phase + speed * t) % span if speed > 0 else span - ((phase - speed * t) % span))
            self._draw_player(img, x, y0 + 0.05 * math.sin(3 * t + i), "C")
        tau = t % 2.4
        if tau < 1.6:  # bola na quadra vizinha: voo curto, cai e some
            bx = -3.0 + 6.0 * ((t // 2.4) % 4) + 4.0 * tau
            bz = 1.5 + 7.5 * tau - 0.5 * GRAVITY * tau * tau
            if bz > 0:
                by = 26.0
                u, v = self.camera.project_point(bx, by, bz)
                r = max(2.0, self.camera.radius_px(bx, by, bz, BALL_RADIUS_M))
                cv2.circle(img, (int(u * 16), int(v * 16)), int(r * 16), (60, 200, 240), -1, cv2.LINE_AA, 4)

    def _draw_ball(self, img: np.ndarray, t: float, st: tuple, ball_px: tuple) -> np.ndarray:
        x, y, z = st
        u, v, r = ball_px
        gx, gy = self.camera.project_point(x, y, 0.0)  # sombra (sol a pino)
        sh = 16  # desenho com precisão subpixel (shift de 4 bits)
        shadow_alpha = max(0.15, 0.6 - z * 0.08)
        ov = img.copy()
        cv2.ellipse(ov, (int(gx * sh), int(gy * sh)), (int(r * sh), int(max(1.5, r / 3) * sh)),
                    0, 0, 360, (60, 90, 110), -1, cv2.LINE_AA, 4)
        img = cv2.addWeighted(ov, shadow_alpha, img, 1 - shadow_alpha, 0)
        if "motion_blur" in self.stress:
            return self._draw_ball_blurred(img, t)
        self._paint_ball(img, t, u, v, r)
        return img

    def _paint_ball(self, img: np.ndarray, t: float, u: float, v: float, r: float) -> None:
        sh = 16
        if "low_contrast" in self.stress:
            fill, edge, stripe = (175, 218, 236), (150, 196, 218), (160, 190, 210)
        else:
            fill, edge, stripe = (40, 210, 250), (30, 60, 200), (200, 90, 40)
        c = (int(u * sh), int(v * sh))
        cv2.circle(img, c, int(r * sh), fill, -1, cv2.LINE_AA, 4)
        cv2.circle(img, c, int(r * sh), edge, max(1, int(r // 5)), cv2.LINE_AA, 4)
        ang = (t * 12) % (2 * math.pi)
        cv2.line(
            img,
            (int((u - r * 0.8 * math.cos(ang)) * sh), int((v - r * 0.8 * math.sin(ang)) * sh)),
            (int((u + r * 0.8 * math.cos(ang)) * sh), int((v + r * 0.8 * math.sin(ang)) * sh)),
            stripe, max(1, int(r // 5)), cv2.LINE_AA, 4,
        )

    def _draw_ball_blurred(self, img: np.ndarray, t: float) -> np.ndarray:
        """Exposição de meio quadro: média de 7 posições da bola nesse intervalo."""
        exp = 0.5 / self.fps
        subs = [self.ball_image(t + exp * (i / 6 - 0.5)) for i in range(7)]
        subs = [b for b in subs if b is not None]
        if not subs:
            return img
        h, w = img.shape[:2]
        pad = max(b[2] for b in subs) + 3
        x0 = int(max(0, min(b[0] for b in subs) - pad))
        x1 = int(min(w, max(b[0] for b in subs) + pad + 1))
        y0 = int(max(0, min(b[1] for b in subs) - pad))
        y1 = int(min(h, max(b[1] for b in subs) + pad + 1))
        if x1 <= x0 or y1 <= y0:
            return img
        base = img[y0:y1, x0:x1]
        acc = np.zeros(base.shape, np.float32)
        for u, v, r in subs:
            tile = base.copy()
            self._paint_ball(tile, t, u - x0, v - y0, r)
            acc += tile
        img[y0:y1, x0:x1] = (acc / len(subs)).astype(np.uint8)
        return img

    def close(self) -> None:
        pass

    @property
    def nominal_fps(self) -> float | None:
        return self.fps

    @property
    def description(self) -> str:
        extra = f" + {', '.join(STRESS_OPTIONS[k] for k in sorted(self.stress))}" if self.stress else ""
        return f"Simulação {self.width}x{self.height}@{self.fps:g}{extra}"
