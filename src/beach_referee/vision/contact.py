"""Detecção do contato da bola com a areia (Fase 3).

Entrada: a trajetória do rastreador, quadro a quadro. Saída: `ContactEvent`
com instante, ponto na imagem, ponto na quadra (metros), confiança e as
evidências usadas, para que o operador (e a Fase 4) saiba por que o sistema
decidiu.

Como funciona
-------------
1. **Candidatos.** O fim de cada trecho em que a bola DESCE e a trajetória
   "quebra": o ponto seguinte desvia da parábola (ressalto, parada ou toque),
   ou a bola some ainda descendo (pouso escondido atrás de um jogador).
2. **Chão ou jogador?** Toques de jogadores também quebram a trajetória. São
   separados por duas evidências independentes:
   - altura 3D no instante do contato, pelo ajuste balístico com a câmera
     estimada da calibração (`court.camera`): no chão o centro da bola está a
     ~0,1 m; numa recepção está a ~0,9 m;
   - rebote: na areia a bola perde quase toda a velocidade (quica baixo e
     para); depois de um toque ela sai rápida.
3. **Instante e ponto.** Interseção entre a curva antes e a curva depois do
   contato (com subquadro de precisão). Se o contato não foi visto, o
   ajuste 3D é extrapolado até a bola tocar o chão. O ponto na quadra é onde
   o raio da câmera cruza o plano z = raio da bola.
4. **Incerteza (m).** Resolução local + discordância entre os métodos. Ela vai
   para a decisão dentro/fora: lance mais perto da linha que a incerteza vai
   para revisão humana.

Limitações: um toque de jogador rente à areia, com bola saindo devagar, pode
parecer contato com o chão. Areia levantada e o encontro da bola com a
sombra (evidências da imagem) ainda não são usados.
"""

from __future__ import annotations

import math
import secrets
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from beach_referee.court import CourtCalibration
from beach_referee.court.camera import (
    CameraModel,
    ballistic_position,
    fit_ballistic,
    fit_ballistic_drag,
    integrate_drag,
    size_consistency,
)
from beach_referee.court.model import DEFAULT_CONTACT_RADIUS, classify_court_point
from beach_referee.vision.interfaces import BallTrack, ContactEvent, TrackPoint

BALL_RADIUS_M = 0.105
GRAVITY = 9.81


@dataclass
class ContactConfig:
    pre_window_s: float = 0.25  # pontos antes do candidato usados na curva da imagem
    fit3d_window_s: float = 0.40  # pontos usados no ajuste balístico 3D
    min_pre_points: int = 4
    min_descent_px_s: float = 120.0  # (1280 px) descida mínima na imagem
    min_descent_mps: float = 1.5  # descida mínima em 3D (com câmera)
    kink_px: float = 2.0  # (1280 px) desvio mínimo da parábola para "quebra"
    kink_radius_frac: float = 0.45
    max_gap_s: float = 0.075  # até ~2 quadros a 30 fps: contato observado
    post_window_s: float = 0.25  # dados depois do candidato antes de decidir
    lost_wait_s: float = 0.40  # bola sumiu descendo: espera para ver se volta
    rebound_ok: float = 0.45  # velocidade depois / antes (imagem)
    rebound_max: float = 0.75  # acima disso é toque de jogador
    height_ok_m: float = 0.20  # erro de altura aceito sem penalidade
    height_max_m: float = 0.60  # centro da bola acima disso no contato: não é chão
    suppress_s: float = 1.2  # quiques seguintes do mesmo pouso não viram contato
    court_margin_m: float = 4.0
    contact_radius_m: float = DEFAULT_CONTACT_RADIUS
    drag: float = 0.036  # 1/m (½ ρ Cd A / m da bola de praia); 0 = sem arrasto
    pixel_sigma: float = 1.5  # (1280 px) erro típico da posição detectada
    ref_width: float = 1280.0


@dataclass
class _Fit:
    t_ref: float
    cx: np.ndarray  # polinômios (grau 2) em t - t_ref
    cy: np.ndarray

    def at(self, t: float) -> tuple[float, float]:
        d = t - self.t_ref
        return float(np.polyval(self.cx, d)), float(np.polyval(self.cy, d))

    def vel(self, t: float) -> tuple[float, float]:
        d = t - self.t_ref
        return float(np.polyval(np.polyder(self.cx), d)), float(np.polyval(np.polyder(self.cy), d))


def _fit_image(points: list[TrackPoint], t_ref: float) -> _Fit:
    t = np.array([p.t for p in points]) - t_ref
    xy = np.array([p.raw for p in points])
    deg = 2 if len(points) >= 4 else 1
    cx = np.polyfit(t, xy[:, 0], deg)
    cy = np.polyfit(t, xy[:, 1], deg)
    if deg == 1:
        cx, cy = np.concatenate([[0.0], cx]), np.concatenate([[0.0], cy])
    return _Fit(t_ref, cx, cy)


@dataclass
class _Fit3D:
    """Trajetória 3D ajustada (gravidade + arrasto). Tempos absolutos."""

    t0: float
    p0: np.ndarray
    v0: np.ndarray
    rms: float
    drag: float

    def _state(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        d = max(0.0, t - self.t0)
        p, v = integrate_drag(self.p0, self.v0, np.array([d]), self.drag, GRAVITY)
        return p[0], v[0]

    def pos(self, t: float) -> np.ndarray:
        return self._state(t)[0]

    def vz(self, t: float) -> float:
        return float(self._state(t)[1][2])

    def time_at_height(self, z: float, horizon_s: float = 1.5) -> float | None:
        """Instante (descendo) em que o centro da bola passa pela altura z."""
        step = 1 / 240
        ts = np.arange(0.0, horizon_s, step)
        p, v = integrate_drag(self.p0, self.v0, ts, self.drag, GRAVITY)
        below = np.nonzero((p[:-1, 2] > z) & (p[1:, 2] <= z) & (v[1:, 2] < 0))[0]
        if len(below) == 0:
            return None
        j = int(below[0])
        f = (p[j, 2] - z) / max(1e-9, p[j, 2] - p[j + 1, 2])
        return self.t0 + float(ts[j] + f * step)


def _boundary_normal(x: float, y: float, length: float, width: float) -> np.ndarray:
    """Direção perpendicular à linha mais próxima (onde o erro decide dentro/fora)."""
    if 0 <= x <= length and 0 <= y <= width:
        d = {(1.0, 0.0): min(x, length - x), (0.0, 1.0): min(y, width - y)}
        return np.array(min(d, key=d.get))
    cx, cy = min(max(x, 0.0), length), min(max(y, 0.0), width)
    n = np.array([x - cx, y - cy])
    norm = float(np.linalg.norm(n))
    return n / norm if norm > 1e-9 else np.array([1.0, 0.0])


@dataclass
class _TrackState:
    track_id: int
    points: list[TrackPoint] = field(default_factory=list)
    orphans: list[TrackPoint] = field(default_factory=list)
    done_until: float = -math.inf


class ContactDetector:
    """Implementa o contrato `ContactDetector` (interfaces.py)."""

    def __init__(self, config: ContactConfig | None = None) -> None:
        self.cfg = config or ContactConfig()
        self.cal: CourtCalibration | None = None
        self.cam: CameraModel | None = None
        self.k = 1.0
        self.frame_dt = 1 / 30
        self.reset()

    def reset(self) -> None:
        self._state: _TrackState | None = None
        self._suppress_until = -math.inf
        self._run = secrets.token_hex(3)  # IDs únicos mesmo após reinícios
        self.events: deque[ContactEvent] = deque(maxlen=200)
        self.candidates_rejected = 0
        # por que cada candidato foi recusado (diagnóstico de vídeos reais; Fase 5)
        self.rejections: deque[dict[str, Any]] = deque(maxlen=200)

    def configure(self, cal: CourtCalibration | None, width: int, height: int) -> None:
        self.k = max(0.25, width / self.cfg.ref_width)
        self.cal = cal.scaled_to(width, height) if cal else None
        self.cam = self.cal.camera() if self.cal else None

    # ----------------------------------------------------------------- ciclo
    def update(
        self,
        track: BallTrack | None,
        timestamp: float,
        finished: list[BallTrack] | None = None,
    ) -> list[ContactEvent]:
        out: list[ContactEvent] = []
        st = self._state
        for fin in finished or []:
            if st is not None and fin.track_id == st.track_id:
                # a trajetória encerrada teve a cauda lenta cortada; a cópia local não
                merged = {p.seq: p for p in fin.points}
                merged.update({p.seq: p for p in st.points if p.seq not in merged})
                st.points = sorted(merged.values(), key=lambda p: p.t)
                st.orphans = list(fin.orphans)
                out += self._scan(st, timestamp, final=True)
                self._state = st = None
        if track is not None:
            if st is None or st.track_id != track.track_id:
                if st is not None:
                    out += self._scan(st, timestamp, final=True)
                st = self._state = _TrackState(track.track_id)
            # cópia das referências: o rastreador pode cortar/reescrever pontos recentes
            st.points = list(track.points)
            st.orphans = list(track.orphans)
            out += self._scan(st, timestamp, final=False)
        elif st is not None and timestamp - (st.points[-1].t if st.points else timestamp) > 1.0:
            out += self._scan(st, timestamp, final=True)
            self._state = None
        for ev in out:
            self.events.append(ev)
        return out

    def flush(self, timestamp: float) -> list[ContactEvent]:
        if self._state is None:
            return []
        out = self._scan(self._state, timestamp, final=True)
        self._state = None
        self.events.extend(out)
        return out

    # ------------------------------------------------------------- candidatos
    def _scan(self, st: _TrackState, now: float, final: bool) -> list[ContactEvent]:
        cfg, k = self.cfg, self.k
        M = [p for p in st.points if p.measured]
        out: list[ContactEvent] = []
        for i, p in enumerate(M):
            if p.t <= st.done_until:
                continue
            if not final and p.t > now - 2.5 * self.frame_dt:
                break  # pontos muito recentes ainda podem ser revistos pelo rastreador
            pre = [q for q in M[: i + 1] if q.t >= p.t - cfg.pre_window_s]
            if len(pre) < cfg.min_pre_points:
                st.done_until = p.t
                continue
            fit = _fit_image(pre, p.t)
            nxt = M[i + 1] if i + 1 < len(M) else None
            orph = self._orphans_after(st, p, fit)
            if orph and (nxt is None or nxt.t - p.t > cfg.max_gap_s):
                # a bola foi vista logo depois, mas o rastreador não confirmou o quique
                if not final and now - p.t < cfg.post_window_s:
                    break
                st.done_until = p.t
                if p.t < self._suppress_until:
                    continue
                ev = self._analyze(st, M, i, fit, "kink", orph[0].t - p.t, post_override=orph)
                if ev is not None:
                    out.append(ev)
                    self._suppress_until = ev.timestamp + cfg.suppress_s
                else:
                    self.candidates_rejected += 1
                continue
            if nxt is None:
                if not final and now - p.t < cfg.lost_wait_s:
                    break  # a bola pode reaparecer
                kind, gap = "lost", None
            else:
                gap = nxt.t - p.t
                px, py = fit.at(nxt.t)
                dev = math.hypot(px - nxt.raw[0], py - nxt.raw[1])
                extra = max(0.0, gap - 1.5 * self.frame_dt)
                tol = max(cfg.kink_px * k, cfg.kink_radius_frac * p.r) + 120.0 * k * extra
                if dev <= tol:
                    st.done_until = p.t  # voo contínuo
                    continue
                kind = "kink" if gap <= cfg.max_gap_s else "gap"
                if not final and now - p.t < cfg.post_window_s:
                    break  # espera os dados de depois do contato
            st.done_until = p.t
            if p.t < self._suppress_until:
                continue
            ev = self._analyze(st, M, i, fit, kind, gap)
            if ev is not None:
                out.append(ev)
                self._suppress_until = ev.timestamp + cfg.suppress_s
            else:
                self.candidates_rejected += 1
        return out

    def _why(self, t: float, reason: str, **values: Any) -> None:
        self.rejections.append({"t": round(t, 3), "reason": reason,
                                **{k: (round(float(v), 3) if v is not None else None) for k, v in values.items()}})
        return None

    def _ground_point(self, u: float, v: float, radius_px: float) -> tuple[float, float] | None:
        if self.cam is not None:
            return self.cam.intersect_height(u, v, BALL_RADIUS_M)
        if self.cal is not None:
            return self.cal.image_to_court((u, v + radius_px))
        return None

    def _jacobian(self, u: float, v: float, radius_px: float) -> np.ndarray:
        """d(x, y da quadra) / d(u, v da imagem), por diferenças finitas."""
        p0 = self._ground_point(u, v, radius_px)
        pu = self._ground_point(u + 1.0, v, radius_px)
        pv = self._ground_point(u, v + 1.0, radius_px)
        if p0 is None or pu is None or pv is None:
            return np.eye(2) * 0.05
        return np.array([[pu[0] - p0[0], pv[0] - p0[0]], [pu[1] - p0[1], pv[1] - p0[1]]])

    def _orphans_after(self, st: _TrackState, p: TrackPoint, fit: _Fit) -> list[TrackPoint]:
        """Órfãs logo depois de p que NÃO seguem a parábola (quique não confirmado)."""
        cfg, k = self.cfg, self.k
        cand = sorted(
            (o for o in st.orphans if p.t < o.t <= p.t + cfg.max_gap_s + cfg.post_window_s),
            key=lambda o: o.t,
        )
        if len(cand) < 2 or cand[0].t - p.t > cfg.max_gap_s:
            return []
        px, py = fit.at(cand[0].t)
        tol = max(cfg.kink_px * k, cfg.kink_radius_frac * p.r)
        if math.hypot(px - cand[0].raw[0], py - cand[0].raw[1]) <= tol:
            return []
        # perto do fim da trajetória: até ~3 raios por quadro de distância
        reach = 3 * p.r + 3 * p.r * (cand[0].t - p.t) / self.frame_dt
        if math.hypot(cand[0].raw[0] - p.raw[0], cand[0].raw[1] - p.raw[1]) > reach:
            return []
        dedup: dict[int, TrackPoint] = {o.seq: o for o in cand}
        return [dedup[s] for s in sorted(dedup)]

    # --------------------------------------------------------------- análise
    def _analyze(
        self,
        st: _TrackState,
        M: list[TrackPoint],
        i: int,
        fit: _Fit,
        kind: str,
        gap: float | None,
        post_override: list[TrackPoint] | None = None,
    ) -> ContactEvent | None:
        cfg, k, cam = self.cfg, self.k, self.cam
        p = M[i]
        R = BALL_RADIUS_M
        vx, vy = fit.vel(p.t)
        pre_speed = math.hypot(vx, vy)
        radius = float(np.median([q.r for q in M[max(0, i - 6): i + 1]]))

        # ---- depois do candidato (barato: decide primeiro os toques de jogador óbvios)
        if post_override is not None:
            post = post_override[:6]
        else:
            post = [q for q in M[i + 1:] if q.t <= M[i + 1].t + cfg.post_window_s] if i + 1 < len(M) else []
            post = post[:6]
        rebound = None
        post_fit = None
        if len(post) >= 2:
            post_fit = _fit_image(post[:2] if len(post) < 4 else post, post[0].t)
            # velocidade média depois do contato (linear nos primeiros pontos)
            pts = np.array([q.raw for q in post[:4]])
            ts = np.array([q.t for q in post[:4]])
            sp = np.polyfit(ts - ts[0], pts, 1)[0]
            rebound = float(math.hypot(*sp) / max(1e-6, pre_speed))
        elif len(post) == 1 and gap:
            q = post[0]
            rebound = float(math.hypot(q.raw[0] - p.raw[0], q.raw[1] - p.raw[1]) / gap / max(1e-6, pre_speed))
        if rebound is not None and rebound > cfg.rebound_max:
            return self._why(p.t, "rebote", rebound=rebound)  # saiu rápido: toque de jogador

        # ---- ajuste 3D (precisa da câmera estimada pela calibração)
        f3: _Fit3D | None = None
        size_ratio: float | None = None
        if cam is not None:
            pts3 = [q for q in M[: i + 1] if q.t >= p.t - cfg.fit3d_window_s]
            if len(pts3) >= 5:
                ts3 = np.array([q.t for q in pts3])
                uv3 = np.array([q.raw for q in pts3])
                try:
                    # triagem rápida (sem arrasto): bola claramente alta ou subindo não é chão
                    p0, v0, _ = fit_ballistic(cam, ts3, uv3)
                    # o tamanho da bola confere com a profundidade do ajuste? (efeito, vento)
                    # Só diagnóstico: o tamanho aparente varia demais com borrão e compressão
                    # para servir de medida de profundidade (Fase 5, teste de estresse).
                    size_ratio = size_consistency(
                        cam, [ballistic_position(p0, v0, q.t - ts3[0]) for q in pts3], [q.r for q in pts3], R)
                    d = p.t - ts3[0]
                    z_lin = p0[2] + v0[2] * d - 0.5 * GRAVITY * d * d
                    vz_lin = v0[2] - GRAVITY * d
                    if z_lin - R > cfg.height_max_m + 0.5 or vz_lin > 0:
                        return self._why(p.t, "alto-ou-subindo", height=z_lin, vz=vz_lin, size_ratio=size_ratio)
                    p0, v0, rms = fit_ballistic_drag(cam, ts3, uv3, cfg.drag)
                    f3 = _Fit3D(pts3[0].t, p0, v0, rms, cfg.drag)
                except (ValueError, np.linalg.LinAlgError):
                    f3 = None

        # ---- descendo?
        if f3 is not None:
            descending = f3.vz(p.t) <= -cfg.min_descent_mps
        else:
            descending = vy >= cfg.min_descent_px_s * k
        if not descending:
            return self._why(p.t, "nao-desce", vz=f3.vz(p.t) if f3 is not None else None, vy_px=vy)

        # ---- instante do contato
        t_last = p.t
        t_next = post[0].t if post else t_last + 0.3
        t3d = f3.time_at_height(R) if f3 is not None else None
        observed = False
        if kind == "kink" and post_fit is not None:
            ts = np.linspace(t_last, t_next, 41)
            d = [math.dist(fit.at(t), post_fit.at(t)) for t in ts]
            t_c = float(ts[int(np.argmin(d))])
            observed = True
        elif t3d is not None:
            t_c = float(min(max(t3d, t_last), t_next))
        else:
            t_c = t_last + 0.5 * (t_next - t_last if post else self.frame_dt)
        u, v = fit.at(t_c)

        # ---- altura no contato (3D) e decisão chão x jogador
        height = None
        if f3 is not None:
            height = float(f3.pos(t_c)[2])
            if height - R > cfg.height_max_m:
                return self._why(p.t, "altura", height=height, rms=f3.rms)

        # ---- ponto na quadra
        court_pt = None
        alt_pt = None
        method = ""
        if cam is not None:
            court_pt = cam.intersect_height(u, v, R)
            method = "raio-da-camera"
            if f3 is not None and t3d is not None:
                q = f3.pos(t3d)
                alt_pt = (float(q[0]), float(q[1]))
            if court_pt is None and alt_pt is not None:
                court_pt, method = alt_pt, "ajuste-3d"
        if court_pt is None and self.cal is not None:
            # sem câmera 3D: base da bola na imagem ≈ ponto no chão
            court_pt = self.cal.image_to_court((u, v + radius))
            method = "homografia"
        if court_pt is None:
            return self._why(p.t, "fora-da-imagem")

        # ---- incerteza (m): covariância 2x2 no chão, propagada da imagem
        L = self.cal.length if self.cal else 16.0
        Wd = self.cal.width if self.cal else 8.0
        J = self._jacobian(u, v, radius)  # metros por pixel, por direção
        sig = cfg.pixel_sigma * k
        C = (sig**2) * (J @ J.T)
        dt_unc = self.frame_dt / 8 if observed else 0.5 * self.frame_dt
        dv = J @ np.array([vx, vy]) * dt_unc  # erro do instante -> deslocamento ao longo da trajetória
        C += np.outer(dv, dv)
        if alt_pt is not None:
            # os dois métodos (raio da câmera × ajuste 3D) discordam: a diferença também é erro.
            # Quique visto: o raio é o principal, a discordância pesa metade (compressão, borrão).
            dd = np.subtract(court_pt, alt_pt) * (0.5 if observed else 1.0)
            C += np.outer(dd, dd)
        normal = _boundary_normal(court_pt[0], court_pt[1], L, Wd)
        uncertainty = max(0.01, float(math.sqrt(max(0.0, normal @ C @ normal))))
        uncertainty_xy = [round(float(math.sqrt(max(0.0, C[0, 0]))), 3), round(float(math.sqrt(max(0.0, C[1, 1]))), 3)]

        # ---- confiança
        conf = 1.0
        factors: dict[str, float] = {}

        def penal(name: str, value: float) -> None:
            nonlocal conf
            value = max(0.3, min(1.0, value))
            factors[name] = round(value, 3)
            conf *= value

        if rebound is None:
            penal("rebote", 0.8)
        elif rebound > cfg.rebound_ok:
            penal("rebote", 1.0 - 0.6 * (rebound - cfg.rebound_ok) / (cfg.rebound_max - cfg.rebound_ok))
        if height is None:
            penal("altura", 0.75)
        else:
            dz = abs(height - R)
            if dz > cfg.height_ok_m:
                penal("altura", 1.0 - 0.6 * (dz - cfg.height_ok_m) / (cfg.height_max_m - cfg.height_ok_m))
        penal("observacao", {"kink": 1.0, "gap": 0.75, "lost": 0.55}[kind] if not (kind == "kink" and not observed) else 0.85)
        if f3 is not None and f3.rms > 1.5 * k:
            penal("ajuste", max(0.6, 1.0 - 0.1 * (f3.rms / k - 1.5)))
        n_pre = sum(1 for q in M[: i + 1] if q.t >= p.t - cfg.pre_window_s)
        if n_pre < 6:
            penal("pontos", 0.85)
        x, y = court_pt
        m = cfg.court_margin_m
        if not (-m <= x <= L + m and -m <= y <= Wd + m):
            penal("fora-da-area", 0.5)
        conf = max(0.0, min(1.0, conf))

        call = classify_court_point(x, y, L, Wd, cfg.contact_radius_m, uncertainty).to_dict()
        evidence: dict[str, Any] = {
            "track_id": st.track_id,
            "court_point": [round(x, 3), round(y, 3)],
            "alt_court_point": [round(alt_pt[0], 3), round(alt_pt[1], 3)] if alt_pt else None,
            "uncertainty_m": round(uncertainty, 3),  # perpendicular à linha mais próxima
            "uncertainty_xy_m": uncertainty_xy,
            "call": call,
            "method": method,
            "kind": kind,
            "observed": observed,
            "height_m": None if height is None else round(height, 3),
            "rebound": None if rebound is None else round(rebound, 3),
            "pre_points": n_pre,
            "fit_rms_px": None if f3 is None else round(f3.rms, 2),
            "size_ratio": None if size_ratio is None else round(size_ratio, 3),
            "descent_px_s": round(vy, 1),
            "factors": factors,
            "camera_3d": cam is not None,
        }
        return ContactEvent(
            id=f"c{self._run}-{st.track_id}-{p.seq}",
            image_point=(round(u, 2), round(v, 2)),
            timestamp=t_c,
            frame_seq=p.seq,
            confidence=round(conf, 3),
            evidence=evidence,
        )
