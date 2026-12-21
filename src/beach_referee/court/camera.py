"""Modelo de câmera (pinhole) estimado a partir da calibração da quadra.

A homografia quadra -> imagem só descreve o CHÃO. Para saber se a bola
tocou a areia é preciso raciocinar em 3D: um ponto 30 cm acima da areia
aparece na imagem no mesmo lugar que um ponto do chão mais distante. Com uma
câmera lateral baixa, um erro de altura vira um erro de profundidade várias
vezes maior (1 / tan(ângulo de inclinação)).

Hipóteses (padrão em câmeras comuns): pixels quadrados, sem inclinação e
centro óptico no centro da imagem. A distância focal sai das duas restrições
de ortogonalidade da rotação (Zhang, 2000). Lentes com distorção forte
(grande-angulares) violam o modelo e precisam ser corrigidas antes.

Sistema de coordenadas: x, y da quadra (metros, ver `court.model`), z para cima.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


class CameraModelError(ValueError):
    pass


@dataclass
class CameraModel:
    K: np.ndarray  # 3x3 intrínsecos
    P: np.ndarray  # 3x4 projeção (mundo -> imagem)
    center: np.ndarray  # posição da câmera (x, y, z) em metros
    image_size: tuple[int, int]
    focal_consistency: float = 0.0  # diferença relativa entre as 2 estimativas da focal

    # --------------------------------------------------------------- criação
    @classmethod
    def look_at(
        cls,
        center: tuple[float, float, float],
        target: tuple[float, float, float],
        focal_px: float,
        image_size: tuple[int, int],
    ) -> CameraModel:
        """Câmera ideal (usada pela simulação)."""
        c = np.asarray(center, float)
        fwd = np.asarray(target, float) - c
        fwd /= np.linalg.norm(fwd)
        up_world = np.array([0.0, 0.0, 1.0])
        right = np.cross(fwd, up_world)
        right /= np.linalg.norm(right)
        down = np.cross(fwd, right)  # eixo y da imagem aponta para baixo
        R = np.vstack([right, down, fwd])
        w, h = image_size
        K = np.array([[focal_px, 0, w / 2], [0, focal_px, h / 2], [0, 0, 1.0]])
        P = K @ np.hstack([R, (-R @ c)[:, None]])
        return cls(K, P, c, (int(w), int(h)))

    @classmethod
    def from_homography(cls, H_court_to_img: np.ndarray, image_size: tuple[int, int]) -> CameraModel:
        """Recupera focal, rotação e posição da câmera a partir da homografia do chão."""
        w, h = image_size
        cx, cy = w / 2.0, h / 2.0
        T = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1.0]])
        A = T @ np.asarray(H_court_to_img, float)
        A = A / np.linalg.norm(A)
        a1, a2 = A[:, 0], A[:, 1]
        # Com K = diag(f, f, 1) e w = 1/f²:
        #   ortogonalidade: (a1x a2x + a1y a2y) w + a1z a2z = 0
        #   mesma norma:    (a1x²+a1y² - a2x²-a2y²) w + (a1z² - a2z²) = 0
        eqs = [
            (a1[0] * a2[0] + a1[1] * a2[1], a1[2] * a2[2]),
            (a1[0] ** 2 + a1[1] ** 2 - a2[0] ** 2 - a2[1] ** 2, a1[2] ** 2 - a2[2] ** 2),
        ]
        den = sum(c * c for c, _ in eqs)
        if den < 1e-18:
            raise CameraModelError("Perspectiva insuficiente para estimar a câmera")
        wv = -sum(c * d for c, d in eqs) / den
        if wv <= 0:
            raise CameraModelError("Calibração incompatível com uma câmera real (focal inválida)")
        f = 1.0 / math.sqrt(wv)
        singles = [-d / c for c, d in eqs if abs(c) > 1e-12 and -d / c > 0]
        fs = [1 / math.sqrt(s) for s in singles]
        consistency = (max(fs) - min(fs)) / f if len(fs) == 2 else 0.0
        if not (0.2 * w <= f <= 8.0 * w):
            raise CameraModelError(f"Focal estimada fora do plausível ({f:.0f} px)")

        K = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
        B = np.linalg.inv(K) @ np.asarray(H_court_to_img, float)
        lam = 2.0 / (np.linalg.norm(B[:, 0]) + np.linalg.norm(B[:, 1]))
        r1, r2, t = B[:, 0] * lam, B[:, 1] * lam, B[:, 2] * lam
        if t[2] < 0:  # a quadra tem de estar à frente da câmera
            r1, r2, t = -r1, -r2, -t
        r3 = np.cross(r1, r2)
        U, _, Vt = np.linalg.svd(np.column_stack([r1, r2, r3]))
        R = U @ Vt
        r1, r2, r3 = R[:, 0], R[:, 1], R[:, 2]
        # z do mundo para cima: escolhe o sinal de r3 que põe a câmera acima do chão
        for s in (1.0, -1.0):
            M = np.column_stack([r1, r2, s * r3])
            center = -np.linalg.solve(M, t)
            if center[2] > 0:
                P = K @ np.column_stack([M, t])
                cam = cls(K, P, center, (int(w), int(h)), consistency)
                cam._check()
                return cam
        raise CameraModelError("Câmera estimada abaixo do chão")

    def _check(self) -> None:
        z = float(self.center[2])
        if not (0.3 <= z <= 60):
            raise CameraModelError(f"Altura da câmera estimada implausível ({z:.1f} m)")

    # ------------------------------------------------------------ geometria
    @property
    def focal(self) -> float:
        return float(self.K[0, 0])

    def project(self, pts) -> np.ndarray:
        """Pontos 3D (N,3) -> pixels (N,2)."""
        X = np.atleast_2d(np.asarray(pts, float))
        Xh = np.hstack([X, np.ones((len(X), 1))])
        p = Xh @ self.P.T
        return p[:, :2] / p[:, 2:3]

    def project_point(self, x: float, y: float, z: float) -> tuple[float, float]:
        u, v = self.project([(x, y, z)])[0]
        return float(u), float(v)

    def depth(self, x: float, y: float, z: float) -> float:
        """Distância ao longo do eixo óptico (m)."""
        return float(self.P[2] @ np.array([x, y, z, 1.0]) / np.linalg.norm(self.P[2, :3]))

    def radius_px(self, x: float, y: float, z: float, radius_m: float) -> float:
        return self.focal * radius_m / max(1e-6, self.depth(x, y, z))

    def ray(self, u: float, v: float) -> np.ndarray:
        """Direção (unitária) do raio que passa pelo pixel."""
        M = self.P[:, :3]
        d = np.linalg.solve(M, np.array([u, v, 1.0]))
        d /= np.linalg.norm(d)
        # garante que aponta para a frente da câmera
        if (self.P[2, :3] @ d) < 0:
            d = -d
        return d

    def intersect_height(self, u: float, v: float, z: float) -> tuple[float, float] | None:
        """Ponto (x, y) onde o raio do pixel cruza o plano horizontal de altura z."""
        d = self.ray(u, v)
        if abs(d[2]) < 1e-9:
            return None
        s = (z - self.center[2]) / d[2]
        if s <= 0:
            return None
        p = self.center + s * d
        return float(p[0]), float(p[1])

    def depression_deg(self, x: float, y: float) -> float:
        """Ângulo (graus) entre o raio até o ponto do chão e a horizontal."""
        dx, dy, dz = np.array([x, y, 0.0]) - self.center
        return math.degrees(math.atan2(-dz, math.hypot(dx, dy)))

    def summary(self) -> dict:
        x, y, z = (float(v) for v in self.center)
        return {
            "focal_px": round(self.focal, 1),
            "horizontal_fov_deg": round(math.degrees(2 * math.atan(self.image_size[0] / 2 / self.focal)), 1),
            "position_m": [round(x, 2), round(y, 2), round(z, 2)],
            "height_m": round(z, 2),
            "distance_to_near_sideline_m": round(-y, 2),
            "focal_consistency": round(self.focal_consistency, 3),
        }


def fit_ballistic(
    cam: CameraModel,
    times: np.ndarray,
    pixels: np.ndarray,
    gravity: float = 9.81,
    weights: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Ajusta uma trajetória balística 3D (sem arrasto) a observações de UMA câmera.

    X(t) = p0 + v0 t + ½ g t², com g conhecido. A projeção u = (P1·X)/(P3·X)
    vira linear em (p0, v0) multiplicando pelo denominador, então a solução é
    um mínimo quadrado linear (6 incógnitas). A gravidade, em metros, é o que
    fixa a profundidade ao longo dos raios.

    Retorna (p0, v0, rms_px) com t relativo a times[0].
    """
    t = np.asarray(times, float) - float(times[0])
    uv = np.asarray(pixels, float)
    if len(t) < 4:
        raise ValueError("Pontos insuficientes para o ajuste 3D")
    P = cam.P
    gvec = np.array([0.0, 0.0, -gravity])
    w = np.ones(len(t)) if weights is None else np.asarray(weights, float)
    sol = None
    for _ in range(3):  # reponderação: aproxima o erro em pixels
        rows, rhs = [], []
        for i in range(len(t)):
            ti = t[i]
            g = 0.5 * gvec * ti * ti
            for row, coord in ((P[0], uv[i, 0]), (P[1], uv[i, 1])):
                a = coord * P[2, :3] - row[:3]  # coeficientes de X
                b = row[3] - coord * P[2, 3]
                rows.append(w[i] * np.concatenate([a, a * ti]))
                rhs.append(w[i] * (b - a @ g))
        A, y = np.asarray(rows), np.asarray(rhs)
        sol, *_ = np.linalg.lstsq(A, y, rcond=None)
        p0, v0 = sol[:3], sol[3:]
        X = p0[None] + v0[None] * t[:, None] + 0.5 * gvec[None] * (t * t)[:, None]
        den = np.hstack([X, np.ones((len(t), 1))]) @ P[2]
        if np.any(den <= 0):
            break
        base = np.ones(len(t)) if weights is None else np.asarray(weights, float)
        w = base / den * np.median(den)
    p0, v0 = sol[:3], sol[3:]
    X = p0[None] + v0[None] * t[:, None] + 0.5 * gvec[None] * (t * t)[:, None]
    proj = cam.project(X)
    rms = float(np.sqrt(np.mean(np.sum((proj - uv) ** 2, axis=1))))
    return p0, v0, rms


def size_consistency(cam: CameraModel, positions, radii_px, radius_m: float = 0.105) -> float:
    """Tamanho observado / tamanho previsto pelas posições 3D (mediana). 1,0 = coerente.

    O ajuste 3D com uma câmera usa a gravidade para fixar a escala de profundidade.
    Se a bola tem outra aceleração (efeito/Magnus, vento), a profundidade sai errada,
    e o tamanho aparente da bola denuncia: longe demais = previsto menor que o visto.

    Medido no teste de estresse: o raio do detector clássico tem viés (+18% sem
    perturbação, +50% com borrão) e ruído enorme com compressão. Por isso o valor é
    gravado como evidência, mas NÃO decide nada.
    """
    pos = np.atleast_2d(np.asarray(positions, float))
    pred = np.array([cam.radius_px(*p, radius_m) for p in pos])
    return float(np.median(np.asarray(radii_px, float) / np.maximum(1e-6, pred)))


def ballistic_position(p0: np.ndarray, v0: np.ndarray, t: float, gravity: float = 9.81) -> np.ndarray:
    return p0 + v0 * t + 0.5 * np.array([0.0, 0.0, -gravity]) * t * t


def integrate_drag(
    p0: np.ndarray, v0: np.ndarray, times: np.ndarray, drag: float, gravity: float = 9.81, dt: float = 1 / 240
) -> tuple[np.ndarray, np.ndarray]:
    """Posições e velocidades nos instantes `times` (>= 0, crescentes), com arrasto quadrático."""
    x, y, z = (float(c) for c in p0)
    vx, vy, vz = (float(c) for c in v0)
    out_p = np.zeros((len(times), 3))
    out_v = np.zeros((len(times), 3))
    t = 0.0
    for i, target in enumerate(times):
        while t < target - 1e-12:
            h = min(dt, target - t)
            s = math.sqrt(vx * vx + vy * vy + vz * vz)
            mx = vx - 0.5 * h * drag * s * vx
            my = vy - 0.5 * h * drag * s * vy
            mz = vz - 0.5 * h * (gravity + drag * s * vz)
            x, y, z = x + h * mx, y + h * my, z + h * mz
            sm = math.sqrt(mx * mx + my * my + mz * mz)
            vx, vy, vz = vx - h * drag * sm * mx, vy - h * drag * sm * my, vz - h * (gravity + drag * sm * mz)
            t += h
        out_p[i] = (x, y, z)
        out_v[i] = (vx, vy, vz)
    return out_p, out_v


def fit_ballistic_drag(
    cam: CameraModel,
    times: np.ndarray,
    pixels: np.ndarray,
    drag: float = 0.036,
    gravity: float = 9.81,
    iterations: int = 6,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Como `fit_ballistic`, com arrasto do ar (Gauss-Newton a partir da solução linear).

    `drag` = ½ ρ Cd A / m (1/m); ~0,036 para a bola de praia. Efeito Magnus
    (bola com giro) não é modelado.
    """
    t = np.asarray(times, float) - float(times[0])
    uv = np.asarray(pixels, float)
    p0, v0, _ = fit_ballistic(cam, times, pixels, gravity)
    x = np.concatenate([p0, v0])

    def residual(params: np.ndarray) -> np.ndarray:
        pos, _ = integrate_drag(params[:3], params[3:], t, drag, gravity)
        return (cam.project(pos) - uv).ravel()

    r = residual(x)
    for _ in range(iterations):
        J = np.zeros((len(r), 6))
        for j in range(6):
            dx = np.zeros(6)
            dx[j] = 1e-4 if j < 3 else 1e-3
            J[:, j] = (residual(x + dx) - r) / dx[j]
        step, *_ = np.linalg.lstsq(J, -r, rcond=None)
        x_new = x + step
        r_new = residual(x_new)
        if np.sum(r_new**2) >= np.sum(r**2):
            break
        x, r = x_new, r_new
        if np.linalg.norm(step) < 1e-5:
            break
    rms = float(np.sqrt(np.mean(r.reshape(-1, 2) ** 2) * 2))
    return x[:3], x[3:], rms
