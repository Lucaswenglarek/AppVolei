"""Geometria projetiva: cálculo e aplicação de homografia.

Implementado em NumPy puro (DLT normalizado) para ser testável sem câmera e
independente de OpenCV. Aceita 4 pontos (solução exata) ou mais (mínimos
quadrados), o que permite usar os pontos da rede para refinar a calibração.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

Point = tuple[float, float]


class HomographyError(ValueError):
    pass


def _normalization_matrix(pts: np.ndarray) -> np.ndarray:
    centroid = pts.mean(axis=0)
    mean_dist = np.sqrt(((pts - centroid) ** 2).sum(axis=1)).mean()
    if mean_dist < 1e-9:
        raise HomographyError("Pontos coincidentes")
    s = np.sqrt(2.0) / mean_dist
    return np.array([[s, 0.0, -s * centroid[0]], [0.0, s, -s * centroid[1]], [0.0, 0.0, 1.0]])


def _to_homogeneous(T: np.ndarray, pts: np.ndarray) -> np.ndarray:
    h = np.hstack([pts, np.ones((len(pts), 1))]) @ T.T
    return h[:, :2] / h[:, 2:3]


def compute_homography(src: Sequence[Point], dst: Sequence[Point]) -> np.ndarray:
    """Retorna H (3x3) tal que dst ~ H · src. Requer >= 4 correspondências não degeneradas."""
    s = np.asarray(src, dtype=float)
    d = np.asarray(dst, dtype=float)
    if s.ndim != 2 or s.shape[1] != 2 or s.shape != d.shape:
        raise HomographyError("Listas de pontos devem ter formato Nx2 e mesmo tamanho")
    if len(s) < 4:
        raise HomographyError("São necessários pelo menos 4 pontos")
    if not (np.all(np.isfinite(s)) and np.all(np.isfinite(d))):
        raise HomographyError("Pontos inválidos")

    Ts = _normalization_matrix(s)
    Td = _normalization_matrix(d)
    sn = _to_homogeneous(Ts, s)
    dn = _to_homogeneous(Td, d)

    rows = []
    for (x, y), (u, v) in zip(sn, dn, strict=True):
        rows.append([-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u])
        rows.append([0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v])
    A = np.asarray(rows)
    _, sing, vt = np.linalg.svd(A)
    # Para configurações degeneradas (3 pontos colineares, etc.) o espaço nulo tem
    # dimensão > 1, e o penúltimo valor singular também é ~0.
    if sing[-2] < 1e-8 * sing[0]:
        raise HomographyError("Pontos degenerados (colineares ou repetidos)")
    Hn = vt[-1].reshape(3, 3)
    H = np.linalg.inv(Td) @ Hn @ Ts
    if abs(H[2, 2]) < 1e-15 or not np.all(np.isfinite(H)):
        raise HomographyError("Homografia degenerada")
    return H / H[2, 2]


def apply_homography(H: np.ndarray, pts: Sequence[Point] | Point) -> np.ndarray:
    """Aplica H a um ponto (shape (2,)) ou a uma lista de pontos (shape (N,2))."""
    p = np.asarray(pts, dtype=float)
    single = p.ndim == 1
    p = np.atleast_2d(p)
    h = np.hstack([p, np.ones((len(p), 1))]) @ np.asarray(H).T
    w = h[:, 2:3]
    if np.any(np.abs(w) < 1e-12):
        raise HomographyError("Ponto projetado no infinito (atrás do horizonte)")
    out = h[:, :2] / w
    return out[0] if single else out


def polygon_is_convex(pts: Sequence[Point]) -> bool:
    """Verdadeiro se o polígono (na ordem dada) é convexo e não se auto-intersecta."""
    p = np.asarray(pts, dtype=float)
    n = len(p)
    if n < 3:
        return False
    sign = 0
    for i in range(n):
        a, b, c = p[i], p[(i + 1) % n], p[(i + 2) % n]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cross) < 1e-9:
            return False
        s = 1 if cross > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True
