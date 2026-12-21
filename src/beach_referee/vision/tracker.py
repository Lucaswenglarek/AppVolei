"""Rastreamento da bola com filtro de Kalman (aceleração constante na imagem).

Por que aceleração constante: vista da lateral, a bola em voo descreve uma
parábola na imagem (gravidade), então posição + velocidade + aceleração
prevêem bem o próximo quadro, inclusive enquanto a bola está escondida atrás
de um jogador.

Ciclo de vida de uma trajetória:
  candidata (tentativa) -> confirmada (>= N acertos, movimento rápido e
  consistente) -> "coasting" (bola não vista: posição prevista) -> encerrada
  (sumiu por mais de `max_coast_s` ou ficou parada).

Mudanças bruscas (toque, bloqueio, ressalto na areia) estouram a janela
estatística do Kalman; o rastreador as aceita como *manobra* se o novo ponto
estiver perto, reinicia a velocidade e marca o ponto com `maneuver=True`.
Essa marcação será uma das evidências de contato na Fase 3.

Uma bola em jogo por vez: só uma trajetória confirmada é mantida.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from beach_referee.vision.interfaces import BallDetection, BallTrack, TrackPoint

# Estado por eixo: [posição, velocidade, aceleração]; vetor = [x, vx, ax, y, vy, ay]
_H = np.zeros((2, 6))
_H[0, 0] = 1.0
_H[1, 3] = 1.0


class Kalman:
    def __init__(
        self,
        x: float,
        y: float,
        vx: float = 0.0,
        vy: float = 0.0,
        ax: float = 0.0,
        ay: float = 0.0,
        pos_var: float = 4.0,
        vel_var: float = 1e5,
        acc_var: float = 1e6,
    ) -> None:
        self.s = np.array([x, vx, ax, y, vy, ay], dtype=float)
        self.P = np.diag([pos_var, vel_var, acc_var, pos_var, vel_var, acc_var]).astype(float)

    @staticmethod
    def _blocks(dt: float, jerk_std: float) -> tuple[np.ndarray, np.ndarray]:
        f = np.array([[1, dt, 0.5 * dt * dt], [0, 1, dt], [0, 0, 1]], dtype=float)
        g = np.array([[dt**3 / 6], [dt**2 / 2], [dt]])
        q = (g @ g.T) * jerk_std**2
        F = np.zeros((6, 6))
        Q = np.zeros((6, 6))
        F[:3, :3] = F[3:, 3:] = f
        Q[:3, :3] = Q[3:, 3:] = q
        return F, Q

    def predicted(self, dt: float) -> np.ndarray:
        F, _ = self._blocks(dt, 0.0)
        return F @ self.s

    def predict(self, dt: float, jerk_std: float) -> None:
        F, Q = self._blocks(dt, jerk_std)
        self.s = F @ self.s
        self.P = F @ self.P @ F.T + Q

    def innovation(self, z: tuple[float, float], meas_std: float) -> tuple[float, float]:
        """Retorna (distância de Mahalanobis², distância euclidiana)."""
        y = np.asarray(z) - _H @ self.s
        S = _H @ self.P @ _H.T + np.eye(2) * meas_std**2
        d2 = float(y @ np.linalg.solve(S, y))
        return d2, float(np.hypot(*y))

    def update(self, z: tuple[float, float], meas_std: float) -> None:
        y = np.asarray(z) - _H @ self.s
        S = _H @ self.P @ _H.T + np.eye(2) * meas_std**2
        K = self.P @ _H.T @ np.linalg.inv(S)
        self.s = self.s + K @ y
        self.P = (np.eye(6) - K @ _H) @ self.P

    @property
    def pos(self) -> tuple[float, float]:
        return float(self.s[0]), float(self.s[3])

    @property
    def vel(self) -> tuple[float, float]:
        return float(self.s[1]), float(self.s[4])

    @property
    def pos_std(self) -> float:
        return float(math.sqrt(max(self.P[0, 0], self.P[3, 3])))


def last_v(p: TrackPoint) -> tuple[float, float]:
    return p.vx, p.vy


def _vertical_accel(points: list[TrackPoint]) -> float:
    """Aceleração vertical (px/s², positiva = para baixo) por ajuste quadrático."""
    t = np.array([p.t for p in points]) - points[0].t
    y = np.array([p.y for p in points])
    try:
        c = np.polyfit(t, y, 2)
    except (np.linalg.LinAlgError, ValueError):
        return 0.0
    return float(2 * c[0])


@dataclass
class _Tentative:
    kf: Kalman
    points: list[TrackPoint] = field(default_factory=list)
    hits: int = 1
    misses: int = 0
    last_t: float = 0.0


@dataclass
class TrackerConfig:
    meas_std: float = 1.5  # px
    jerk_std: float = 3000.0  # px/s³ (referência 1280 px de largura)
    gate_chi2: float = 13.8  # 99,9% (2 graus de liberdade)
    confirm_hits: int = 3
    min_straightness: float = 0.8  # deslocamento / caminho percorrido na confirmação
    min_confirm_radii: float = 2.5  # deslocamento mínimo (em raios da bola) para confirmar
    min_confirm_s: float = 0.065  # duração mínima observada antes de confirmar
    min_confirm_speed: float = 120.0  # px/s: bola em jogo se move; cabeças e mãos lentas não confirmam
    max_seed_speed: float = 3000.0  # px/s: deslocamento máximo plausível entre quadros
    max_coast_s: float = 0.35  # tempo máximo prevendo sem ver a bola
    idle_window_s: float = 0.25  # janela para medir se o objeto rastreado está lento
    idle_timeout_s: float = 0.3  # lento por este tempo encerra a trajetória
    # Gravidade vista a 25 m com focal ~0,6 x largura ≈ 300 px/s² (1280 px). Acima de
    # metade disso a bola está em voo, mesmo lenta (ápice).
    flight_accel: float = 150.0
    min_radius_ratio: float = 0.55  # tamanho aceito em relação à bola rastreada
    max_radius_ratio: float = 1.8
    maneuver_hits: int = 3  # pontos consistentes para aceitar um toque/ressalto
    reacquire_growth: float = 90.0  # px/s: quanto a janela de reaquisição cresce com a bola escondida
    # Trajetória fraca (parada, ou perdida) pode ser trocada por outra que se mova como bola.
    # Perdida: só se a nova estiver longe da previsão (senão é a própria bola reaparecendo).
    challenger_min_radii: float = 10.0
    max_points: int = 3000
    ref_width: float = 1280.0


class BallTracker:
    def __init__(self, config: TrackerConfig | None = None, frame_width: float = 1280.0) -> None:
        self.cfg = config or TrackerConfig()
        self.set_frame_width(frame_width)
        self.reset()

    def set_frame_width(self, width: float) -> None:
        self.k = max(0.25, width / self.cfg.ref_width)  # escala parâmetros em px

    def reset(self) -> None:
        self.track: BallTrack | None = None
        self._kf: Kalman | None = None
        self._last_t: float | None = None
        self._last_meas: TrackPoint | None = None
        self._idle_since: float | None = None
        self._tentatives: list[_Tentative] = []
        self._seeds: list[BallDetection] = []
        self._hyp: _Tentative | None = None  # hipótese de manobra (toque/ressalto) a confirmar
        self._next_id = 1
        self.finished: list[BallTrack] = []  # trajetórias encerradas desde a última leitura

    def flush(self) -> None:
        """Encerra a trajetória em andamento (ex.: fim do vídeo)."""
        if self.track is not None:
            self._finish()

    def pop_finished(self) -> list[BallTrack]:
        out, self.finished = self.finished, []
        return out

    # ------------------------------------------------------------------ ciclo
    def update(self, detections: list[BallDetection], timestamp: float, frame_seq: int) -> BallTrack | None:
        if self.track is not None:
            self._update_confirmed(detections, timestamp, frame_seq)
        else:
            self._update_search(detections, timestamp, frame_seq)
        return self.track

    # ------------------------------------------------------------- confirmada
    def _update_confirmed(self, dets: list[BallDetection], t: float, seq: int) -> None:
        cfg, k = self.cfg, self.k
        kf, track = self._kf, self.track
        assert kf is not None and track is not None and self._last_t is not None
        dt = min(0.5, max(1e-3, t - self._last_t))
        self._last_t = t
        kf.predict(dt, cfg.jerk_std * k)
        meas_std = cfg.meas_std * k

        ref_r = self._ball_radius()
        best, best_d2, best_e = None, math.inf, math.inf
        for d in dets:
            # tamanho incompatível com a bola rastreada (fragmentos de corpo, troncos)
            if not (cfg.min_radius_ratio <= d.radius / ref_r <= cfg.max_radius_ratio):
                continue
            d2, e = kf.innovation((d.x, d.y), meas_std)
            if d2 < best_d2:
                best, best_d2, best_e = d, d2, e

        outside = None
        if best is not None and best_d2 > cfg.gate_chi2:
            outside, best = best, None
        if best is not None and track.lost_frames > 0:
            # Bola estava escondida: a incerteza do Kalman cresceu; reaquirir só bem
            # perto da posição prevista para não "pular" para outro objeto.
            hidden_s = t - (self._last_meas.t if self._last_meas else t)
            reacquire = max(3 * ref_r, 8 * k) + cfg.reacquire_growth * k * hidden_s
            if best_e > reacquire:
                outside, best = best, None

        if best is None and self._hyp is not None:
            # Hipótese de manobra aberta: ela se confirma neste quadro?
            if self._advance_hypothesis(dets, t, seq, meas_std):
                return self._finalize_point(track, dt)
            if self._hyp is not None and self._hyp.points[-1].seq == seq:
                hyp_pt = self._hyp.points[-1]
                outside = next((d for d in dets if d.x == hyp_pt.mx and d.y == hyp_pt.my), outside)
            # a detecção usada pela hipótese não pode alimentar o desafiante
        if best is None and outside is not None and self._hyp is None:
            # Candidata fora da janela estatística: possível toque/ressalto.
            # Só vira manobra se for confirmada no próximo quadro (ver _advance_hypothesis).
            self._open_hypothesis(outside, t, seq)

        if best is not None:
            self._hyp = None
            kf.update((best.x, best.y), meas_std)
            x, y = kf.pos
            pt = TrackPoint(t, seq, x, y, best.radius, *kf.vel, measured=True, score=best.score, mx=best.x, my=best.y)
            self._last_meas = pt
            track.lost_frames = 0
            track.status = "tracking"
        else:
            x, y = kf.pos
            r = self._last_meas.r if self._last_meas else 5.0
            pt = TrackPoint(t, seq, x, y, r, *kf.vel, measured=False)
            track.lost_frames += 1
            track.status = "coasting"

        track.points.append(pt)
        self._finalize_point(track, dt)
        if self.track is track:
            self._challenge([d for d in dets if d is not best and d is not outside], t, seq)

    def _challenge(self, dets: list[BallDetection], t: float, seq: int) -> None:
        """Procura, em paralelo, outro objeto que se mova como bola.

        Com uma bola só em jogo, uma trajetória parada (cabeça, bola caída) ou perdida
        não pode impedir que a bola de verdade seja rastreada.
        """
        track = self.track
        assert track is not None
        tent = self._search_step(dets, t, seq)
        if tent is None:
            return
        slow = self._idle_since is not None
        lost = track.lost_frames > 0
        if not (slow or lost):
            return
        if lost and not slow:
            px, py = track.predicted or (track.points[-1].x, track.points[-1].y)
            far = self.cfg.challenger_min_radii * self._ball_radius()
            if math.hypot(tent.points[-1].x - px, tent.points[-1].y - py) < far:
                return
        self._finish(trim_after=self._idle_since)
        self._confirm(tent, t)

    def _ball_radius(self) -> float:
        """Raio de referência: mediana dos últimos pontos medidos."""
        track = self.track
        rs = [p.r for p in (track.points[-15:] if track else []) if p.measured]
        if not rs:
            return self._last_meas.r if self._last_meas else 5.0
        rs.sort()
        return max(1.0, rs[len(rs) // 2])

    # ------------------------------------------------- hipótese de manobra
    def _open_hypothesis(self, d: BallDetection, t: float, seq: int) -> None:
        last = self._last_meas
        if last is None:
            return
        k = self.k
        span = max(1e-3, t - last.t)
        reach = max(6 * d.radius, math.hypot(*last_v(last)) * span * 3, 20 * k)
        if math.hypot(d.x - last.x, d.y - last.y) > reach:
            return
        if not (self.cfg.min_radius_ratio <= d.radius / self._ball_radius() <= self.cfg.max_radius_ratio):
            return
        vx, vy = (d.x - last.x) / span, (d.y - last.y) / span
        ay = float(self._kf.s[5]) if self._kf is not None else 0.0
        kf = Kalman(d.x, d.y, vx, vy, 0.0, ay, vel_var=2e4 * k * k, acc_var=1e6 * k * k)
        first = TrackPoint(t, seq, d.x, d.y, d.radius, vx, vy, measured=True, maneuver=True, score=d.score, mx=d.x, my=d.y)
        self._hyp = _Tentative(kf, [first], hits=1, last_t=t)

    def _advance_hypothesis(self, dets: list[BallDetection], t: float, seq: int, meas_std: float) -> bool:
        """Confirma a manobra se a hipótese achar a bola de novo, rápida. Retorna True se trocou."""
        hyp, cfg, k = self._hyp, self.cfg, self.k
        assert hyp is not None
        dt = min(0.5, max(1e-3, t - hyp.last_t))
        hyp.kf.predict(dt, cfg.jerk_std * k)
        hyp.last_t = t
        match, best_e = None, math.inf
        for d in dets:
            d2, e = hyp.kf.innovation((d.x, d.y), meas_std)
            if (d2 <= cfg.gate_chi2 or e <= max(3 * d.radius, 8 * k)) and e < best_e:
                match, best_e = d, e
        if match is None:
            self._drop_hypothesis()
            return False
        hyp.kf.update((match.x, match.y), meas_std)
        # Velocidade medida pelo deslocamento real (não pelo Kalman, que ainda
        # carrega a velocidade inicial suposta da hipótese).
        p0 = hyp.points[0]
        span = max(1e-3, t - p0.t)
        if math.hypot(match.x - p0.x, match.y - p0.y) / span < cfg.min_confirm_speed * k:
            # objeto lento: cabeça, mão... ou a bola quicando baixo na areia
            hyp.points.append(TrackPoint(t, seq, match.x, match.y, match.radius, 0.0, 0.0, score=match.score,
                                         mx=match.x, my=match.y))
            self._drop_hypothesis()
            return False
        x, y = hyp.kf.pos
        pt = TrackPoint(t, seq, x, y, match.radius, *hyp.kf.vel, measured=True, score=match.score, mx=match.x, my=match.y)
        hyp.points.append(pt)
        hyp.hits += 1
        if hyp.hits < cfg.maneuver_hits:
            return False  # ainda aguardando confirmação; trajetória segue prevista
        track = self.track
        assert track is not None
        first_seq = hyp.points[0].seq
        while track.points and not track.points[-1].measured and track.points[-1].seq >= first_seq:
            track.points.pop()
        track.points.extend(hyp.points)
        self._kf = hyp.kf
        self._last_meas = pt
        self._hyp = None
        track.lost_frames = 0
        track.status = "tracking"
        return True

    def _drop_hypothesis(self) -> None:
        hyp, track = self._hyp, self.track
        self._hyp = None
        if hyp is None or track is None:
            return
        known = {o.seq for o in track.orphans}
        track.orphans.extend(p for p in hyp.points if p.seq not in known)
        del track.orphans[:-60]

    def _finalize_point(self, track: BallTrack, dt: float) -> None:
        cfg, k = self.cfg, self.k
        kf = self._kf
        assert kf is not None
        t = track.points[-1].t
        if len(track.points) > cfg.max_points:
            del track.points[: len(track.points) - cfg.max_points]
        track.velocity = kf.vel
        nx, ny = kf.predicted(dt)[[0, 3]]
        track.predicted = (float(nx), float(ny))

        # Encerramento: sumiu por muito tempo ou ficou parada
        last_seen = self._last_meas.t if self._last_meas else t
        if t - last_seen > cfg.max_coast_s:
            self._finish()
            return
        # Parada: caminho percorrido (pontos medidos) na última janela é curto demais.
        # Uma bola no ápice desacelera por pouco tempo; cabeças, mãos e bola caída
        # na areia ficam lentas por mais tempo.
        recent = [p for p in track.points if p.measured and p.t >= t - cfg.idle_window_s]
        if len(recent) >= 3 and recent[-1].t - recent[0].t >= cfg.idle_window_s * 0.6:
            path = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(recent, recent[1:], strict=False))
            slow = path / (recent[-1].t - recent[0].t) < cfg.min_confirm_speed * k * 0.5
            # No ápice a bola fica lenta, mas continua caindo (gravidade); parada não acelera.
            if slow and len(recent) >= 5 and _vertical_accel(recent) > cfg.flight_accel * k:
                slow = False
        else:
            slow = False
        if slow:
            self._idle_since = self._idle_since if self._idle_since is not None else recent[0].t
            if t - self._idle_since > cfg.idle_timeout_s:
                self._finish(trim_after=self._idle_since)
        else:
            self._idle_since = None

    def _finish(self, trim_after: float | None = None) -> None:
        self._drop_hypothesis()
        track = self.track
        if track is not None:
            if trim_after is not None:
                # o trecho lento final não é voo de bola (ou é a bola já parada)
                while len(track.points) > 2 and track.points[-1].t > trim_after:
                    track.points.pop()
            # remove previsões finais depois do último ponto realmente visto
            while track.points and not track.points[-1].measured:
                track.points.pop()
            track.status = "finished"
            self.finished.append(track)
        self.track = None
        self._kf = None
        self._last_meas = None
        self._idle_since = None
        self._tentatives = []
        self._seeds = []
        self._hyp = None

    # ---------------------------------------------------------------- busca
    def _update_search(self, dets: list[BallDetection], t: float, seq: int) -> None:
        tent = self._search_step(dets, t, seq)
        if tent is not None:
            self._confirm(tent, t)

    def _search_step(self, dets: list[BallDetection], t: float, seq: int) -> _Tentative | None:
        """Avança as trajetórias tentativas; devolve a que já se move como bola (ou None)."""
        cfg, k = self.cfg, self.k
        meas_std = cfg.meas_std * k
        used: set[int] = set()

        # 1) atualizar trajetórias tentativas
        for tent in self._tentatives:
            dt = min(0.5, max(1e-3, t - tent.last_t))
            tent.kf.predict(dt, cfg.jerk_std * k)
            best_i, best_e = -1, math.inf
            for i, d in enumerate(dets):
                if i in used:
                    continue
                d2, e = tent.kf.innovation((d.x, d.y), meas_std)
                gate = max(3 * d.radius, 3 * tent.kf.pos_std, 8 * k)
                if (d2 <= cfg.gate_chi2 or e <= gate) and e < best_e:
                    best_i, best_e = i, e
            tent.last_t = t
            if best_i >= 0:
                d = dets[best_i]
                used.add(best_i)
                tent.kf.update((d.x, d.y), meas_std)
                tent.hits += 1
                tent.misses = 0
                tent.points.append(TrackPoint(t, seq, *tent.kf.pos, d.radius, *tent.kf.vel, score=d.score, mx=d.x, my=d.y))
            else:
                tent.misses += 1
        self._tentatives = [tt for tt in self._tentatives if tt.misses <= 1]

        # 2) confirmar a melhor tentativa que se move como bola
        for tent in sorted(self._tentatives, key=lambda tt: -tt.hits):
            if tent.hits >= cfg.confirm_hits:
                pts = tent.points
                span = pts[-1].t - pts[0].t
                dist = math.hypot(pts[-1].x - pts[0].x, pts[-1].y - pts[0].y)
                path = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(pts, pts[1:], strict=False))
                radius = sorted(p.r for p in pts)[len(pts) // 2]
                coherent = path > 0 and dist / path >= cfg.min_straightness  # sem vai e volta (tremor)
                moved = dist >= cfg.min_confirm_radii * radius
                long_enough = span >= cfg.min_confirm_s  # mesmo critério a 30 ou 60 fps
                if long_enough and coherent and moved and dist / span >= cfg.min_confirm_speed * k:
                    return tent

        # 3) novas tentativas: pares de detecções em quadros consecutivos
        if self._seeds:
            dt_seed = max(1e-3, t - self._seeds[0].timestamp)
            max_disp = cfg.max_seed_speed * k * dt_seed
            for i, d in enumerate(dets):
                if i in used:
                    continue
                for s in self._seeds:
                    disp = math.hypot(d.x - s.x, d.y - s.y)
                    if 0.5 * k < disp <= max_disp and abs(d.radius - s.radius) <= max(2.0, 0.5 * s.radius):
                        vx, vy = (d.x - s.x) / dt_seed, (d.y - s.y) / dt_seed
                        kf = Kalman(d.x, d.y, vx, vy, vel_var=4e3 * k * k, acc_var=1e6 * k * k)
                        p0 = TrackPoint(s.timestamp, s.frame_seq, s.x, s.y, s.radius, vx, vy, score=s.score, mx=s.x, my=s.y)
                        p1 = TrackPoint(t, seq, d.x, d.y, d.radius, vx, vy, score=d.score, mx=d.x, my=d.y)
                        self._tentatives.append(_Tentative(kf, [p0, p1], hits=2, last_t=t))
                        used.add(i)
                        break
            # limitar hipóteses simultâneas
            self._tentatives = sorted(self._tentatives, key=lambda tt: -tt.hits)[:6]
        self._seeds = [d for i, d in enumerate(dets) if i not in used]
        return None

    def _confirm(self, tent: _Tentative, t: float) -> None:
        track = BallTrack(self._next_id, points=list(tent.points))
        self._next_id += 1
        track.velocity = tent.kf.vel
        self.track = track
        self._kf = tent.kf
        self._last_t = t
        self._last_meas = tent.points[-1]
        self._idle_since = None
        self._tentatives = []
        self._seeds = []
        self._hyp = None
