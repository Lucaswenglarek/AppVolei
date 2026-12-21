"""Regras configuráveis de pontuação (padrão: regras oficiais do vôlei de praia).

Padrão FIVB: melhor de 3 sets; sets 1 e 2 até 21, set decisivo até 15;
vantagem mínima de 2 pontos, sem teto; troca de lado a cada 7 pontos somados
(a cada 5 no set decisivo).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

Team = Literal["A", "B"]


def other(team: Team) -> Team:
    return "B" if team == "A" else "A"


@dataclass
class MatchRules:
    sets_to_win: int = 2
    points_per_set: int = 21
    points_deciding_set: int = 15
    win_by: int = 2
    point_cap: int | None = None  # None = sem teto (oficial)
    side_switch_every: int = 7
    side_switch_every_deciding: int = 5

    def __post_init__(self) -> None:
        if self.sets_to_win < 1 or self.sets_to_win > 5:
            raise ValueError("Sets para vencer deve estar entre 1 e 5")
        if self.points_per_set < 1 or self.points_deciding_set < 1:
            raise ValueError("Pontos por set devem ser positivos")
        if self.win_by < 1:
            raise ValueError("Diferença mínima deve ser >= 1")
        if self.point_cap is not None and self.point_cap < max(self.points_per_set, self.points_deciding_set):
            raise ValueError("Teto de pontos deve ser >= pontos do set")
        if self.side_switch_every < 0 or self.side_switch_every_deciding < 0:
            raise ValueError("Troca de lado inválida")

    @property
    def max_sets(self) -> int:
        return 2 * self.sets_to_win - 1

    def is_deciding_set(self, set_index: int) -> bool:
        return self.max_sets > 1 and set_index == self.max_sets - 1

    def target(self, set_index: int) -> int:
        return self.points_deciding_set if self.is_deciding_set(set_index) else self.points_per_set

    def switch_every(self, set_index: int) -> int:
        return self.side_switch_every_deciding if self.is_deciding_set(set_index) else self.side_switch_every

    def set_winner(self, a: int, b: int, set_index: int) -> Team | None:
        target = self.target(set_index)
        for team, mine, theirs in (("A", a, b), ("B", b, a)):
            if self.point_cap is not None and mine >= self.point_cap:
                return team  # type: ignore[return-value]
            if mine >= target and mine - theirs >= self.win_by:
                return team  # type: ignore[return-value]
        return None

    def would_win_set(self, team: Team, a: int, b: int, set_index: int) -> bool:
        na, nb = (a + 1, b) if team == "A" else (a, b + 1)
        return self.set_winner(na, nb, set_index) == team

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> MatchRules:
        if not d:
            return cls()
        allowed = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in allowed})


PRESETS: dict[str, dict[str, Any]] = {
    "oficial": {"label": "Oficial FIVB (melhor de 3: 21/21/15)", "rules": MatchRules().to_dict()},
    "set_unico_21": {
        "label": "Set único até 21",
        "rules": MatchRules(sets_to_win=1, points_per_set=21, points_deciding_set=21).to_dict(),
    },
    "set_unico_15": {
        "label": "Set único até 15",
        "rules": MatchRules(sets_to_win=1, points_per_set=15, points_deciding_set=15, side_switch_every=5).to_dict(),
    },
    "treino_15": {
        "label": "Treino: melhor de 3 (15/15/11)",
        "rules": MatchRules(points_per_set=15, points_deciding_set=11, side_switch_every=5, side_switch_every_deciding=4).to_dict(),
    },
}
