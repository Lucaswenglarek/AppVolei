"""Partida e placar.

O placar é sempre *derivado* do registro de eventos (event sourcing): cada
ponto é um evento imutável que pode ser anulado ou reatribuído. Após qualquer
correção o placar é recalculado do zero, garantindo consistência de sets,
saque, troca de lado e fim de partida.

Decisões automáticas (Fases 3-4) entram por `submit_decision`: com confiança
abaixo do limiar elas viram *revisões pendentes* e não alteram o placar até o
operador confirmar. IDs de evento evitam contar o mesmo lance duas vezes.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from beach_referee.scoring.rules import MatchRules, Team, other

Source = Literal["manual", "auto", "review"]
Side = Literal["left", "right"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id() -> str:
    return uuid.uuid4().hex[:12]


class MatchError(RuntimeError):
    pass


@dataclass
class PointEvent:
    id: str
    team: Team
    source: Source = "manual"
    reason: str = ""
    confidence: float | None = None
    created_at: str = field(default_factory=_now)
    voided: bool = False
    original_team: Team | None = None  # preenchido quando o ponto foi reatribuído
    note: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class PendingReview:
    id: str
    suggested_team: Team | None
    reason: str
    confidence: float | None
    created_at: str = field(default_factory=_now)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class SetScore:
    index: int
    a: int = 0
    b: int = 0
    target: int = 21
    winner: Team | None = None


class Match:
    def __init__(
        self,
        team_a: str = "Equipe A",
        team_b: str = "Equipe B",
        rules: MatchRules | None = None,
        first_server: Team = "A",
        team_a_side: Side = "left",
        review_threshold: float = 0.85,
        match_id: str | None = None,
        created_at: str | None = None,
        court: str | None = None,
    ) -> None:
        if first_server not in ("A", "B"):
            raise ValueError("Saque inicial deve ser 'A' ou 'B'")
        if team_a_side not in ("left", "right"):
            raise ValueError("Lado inicial deve ser 'left' ou 'right'")
        self.id = match_id or datetime.now().strftime("%Y%m%d-%H%M%S-") + _id()[:4]
        self.team_a = team_a.strip() or "Equipe A"
        self.team_b = team_b.strip() or "Equipe B"
        self.rules = rules or MatchRules()
        self.first_server: Team = first_server
        self.team_a_side: Side = team_a_side
        self.review_threshold = float(review_threshold)
        self.created_at = created_at or _now()
        self.updated_at = self.created_at
        self.court = court
        self.owner: str | None = None  # conta que criou (None: administrador)
        self.video = True  # False: só placar, marcado à mão
        self.events: list[PointEvent] = []
        self.pending: list[PendingReview] = []
        self.paused = False
        self.ended_manually = False
        self.ended_at: str | None = None
        self.side_flip = False  # trocas de lado manuais (ex.: início do set 2/3)
        self._seen_event_ids: set[str] = set()
        self._state_cache: dict[str, Any] | None = None

    # ============================================================ comandos
    def award_point(
        self,
        team: Team,
        source: Source = "manual",
        reason: str = "",
        confidence: float | None = None,
        event_id: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> PointEvent | None:
        """Registra um ponto. Retorna None se o event_id já foi processado."""
        if team not in ("A", "B"):
            raise MatchError("Equipe inválida")
        if event_id and event_id in self._seen_event_ids:
            return None
        self._ensure_running()
        ev = PointEvent(
            id=event_id or _id(),
            team=team,
            source=source,
            reason=reason,
            confidence=confidence,
            evidence=evidence or {},
        )
        self._seen_event_ids.add(ev.id)
        self.events.append(ev)
        self._touch()
        return ev

    def submit_decision(
        self,
        team: Team | None,
        confidence: float,
        reason: str,
        event_id: str,
        evidence: dict[str, Any] | None = None,
        force_review: bool = False,
    ) -> Literal["awarded", "review", "duplicate"]:
        """Entrada para decisões automáticas da arbitragem (Fase 4).

        `force_review`: modo assistido, toda decisão espera a confirmação do operador.
        """
        if event_id in self._seen_event_ids:
            return "duplicate"
        self._ensure_running()
        if team is None or force_review or confidence < self.review_threshold:
            self._seen_event_ids.add(event_id)
            self.pending.append(
                PendingReview(event_id, team, reason, confidence, evidence=evidence or {})
            )
            self._touch()
            return "review"
        self.award_point(team, "auto", reason, confidence, event_id, evidence)
        return "awarded"

    def discard_reviews(self) -> int:
        """Descarta todas as revisões pendentes (ex.: lances que sobraram no fim da partida)."""
        n = len(self.pending)
        self.pending.clear()
        self._state_cache = None
        return n

    def resolve_review(self, review_id: str, team: Team | None) -> PointEvent | None:
        """Confirma (team = equipe que pontua) ou descarta (team=None) uma revisão."""
        rev = next((r for r in self.pending if r.id == review_id), None)
        if rev is None:
            raise MatchError("Revisão não encontrada")
        if team is not None:
            self._ensure_running()
        self.pending.remove(rev)
        ev = None
        if team is not None:
            ev = PointEvent(
                id=rev.id,
                team=team,
                source="review",
                reason=rev.reason,
                confidence=rev.confidence,
                evidence=rev.evidence,
                note="Confirmado por revisão humana",
            )
            self.events.append(ev)
        self._touch()
        return ev

    def undo_last(self) -> PointEvent | None:
        for ev in reversed(self.events):
            if not ev.voided:
                ev.voided = True
                ev.note = (ev.note + " | " if ev.note else "") + "Desfeito"
                self.ended_manually = False
                self._touch()
                return ev
        return None

    def correct_point(self, point_id: str, team: Team | None, note: str = "") -> PointEvent:
        """Reatribui o ponto à outra equipe (team) ou anula (team=None)."""
        ev = next((e for e in self.events if e.id == point_id), None)
        if ev is None:
            raise MatchError("Ponto não encontrado")
        if team is None:
            ev.voided = True
            ev.note = note or "Anulado pelo operador"
        else:
            if team not in ("A", "B"):
                raise MatchError("Equipe inválida")
            if ev.voided:
                ev.voided = False
            if team != ev.team:
                if ev.original_team is None:
                    ev.original_team = ev.team
                ev.team = team
            ev.note = note or "Corrigido pelo operador"
        self._touch()
        return ev

    def swap_sides(self) -> None:
        self.side_flip = not self.side_flip
        self._touch()

    def pause(self) -> None:
        if self.is_finished:
            raise MatchError("Partida encerrada")
        self.paused = True
        self._touch()

    def resume(self) -> None:
        self.paused = False
        self._touch()

    def end(self) -> None:
        self.ended_manually = True
        self.paused = False
        self.ended_at = _now()
        self._touch()

    def reopen(self) -> None:
        self.ended_manually = False
        self._touch()

    # ============================================================ consultas
    @property
    def is_finished(self) -> bool:
        return self.ended_manually or self.state()["winner"] is not None

    @property
    def status(self) -> str:
        if self.is_finished:
            return "finished"
        return "paused" if self.paused else "in_progress"

    def _ensure_running(self) -> None:
        if self.is_finished:
            raise MatchError("A partida já foi encerrada")
        if self.paused:
            raise MatchError("A partida está pausada")

    def _touch(self) -> None:
        self._state_cache = None
        self.updated_at = _now()

    def state(self) -> dict[str, Any]:
        """Recalcula o placar a partir dos eventos (resultado em cache)."""
        if self._state_cache is not None:
            return self._state_cache
        r = self.rules
        sets: list[SetScore] = [SetScore(0, target=r.target(0))]
        sets_won = {"A": 0, "B": 0}
        winner: Team | None = None
        server: Team = self.first_server
        points: list[dict[str, Any]] = []
        last_switch_flag = False
        set_just_ended = False
        auto_switches_in_set = 0

        for ev in self.events:
            item = asdict(ev)
            if ev.voided:
                item.update(applied=False, set=None, score_after=None)
                points.append(item)
                continue
            if winner is not None:
                item.update(applied=False, set=None, score_after=None, note=(ev.note or "Após o fim da partida"))
                points.append(item)
                continue
            cur = sets[-1]
            if ev.team == "A":
                cur.a += 1
            else:
                cur.b += 1
            server = ev.team
            total = cur.a + cur.b
            every = r.switch_every(cur.index)
            last_switch_flag = False
            set_just_ended = False
            sw = r.set_winner(cur.a, cur.b, cur.index)
            if every and total % every == 0 and sw is None:
                auto_switches_in_set += 1
                last_switch_flag = True
            item.update(applied=True, set=cur.index + 1, score_after=[cur.a, cur.b])
            points.append(item)
            if sw is not None:
                cur.winner = sw
                sets_won[sw] += 1
                set_just_ended = True
                if sets_won[sw] >= r.sets_to_win:
                    winner = sw
                else:
                    nxt = len(sets)
                    sets.append(SetScore(nxt, target=r.target(nxt)))
                    # Saque alterna a cada set; lados voltam ao inicial
                    server = self.first_server if nxt % 2 == 0 else other(self.first_server)
                    auto_switches_in_set = 0

        cur = sets[-1]
        a_side: Side = self.team_a_side
        if (auto_switches_in_set % 2 == 1) != self.side_flip:
            a_side = "right" if a_side == "left" else "left"
        sides = {"A": a_side, "B": "right" if a_side == "left" else "left"}

        set_point = None
        if winner is None and not self.ended_manually:
            for t in ("A", "B"):
                if r.would_win_set(t, cur.a, cur.b, cur.index):  # type: ignore[arg-type]
                    set_point = t
            match_point = set_point is not None and sets_won[set_point] + 1 >= r.sets_to_win
        else:
            match_point = False

        finished = winner is not None or self.ended_manually
        state = {
            "id": self.id,
            "team_a": self.team_a,
            "team_b": self.team_b,
            "court": self.court,
            "video": self.video,
            "status": "finished" if finished else ("paused" if self.paused else "in_progress"),
            "rules": r.to_dict(),
            "sets": [asdict(s) for s in sets],
            "current_set": cur.index + 1,
            "score": {"A": cur.a, "B": cur.b},
            "sets_won": sets_won,
            "server": None if finished else server,
            "sides": sides,
            "side_switch_now": last_switch_flag and not finished,
            "set_just_ended": set_just_ended,
            "set_point": set_point,
            "match_point": match_point,
            "winner": winner,
            "ended_manually": self.ended_manually,
            "points": points,
            "pending_reviews": [asdict(p) for p in self.pending],
            "review_threshold": self.review_threshold,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "ended_at": self.ended_at,
        }
        self._state_cache = state
        return state

    # ======================================================== serialização
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "team_a": self.team_a,
            "team_b": self.team_b,
            "court": self.court,
            "owner": self.owner,
            "video": self.video,
            "rules": self.rules.to_dict(),
            "first_server": self.first_server,
            "team_a_side": self.team_a_side,
            "review_threshold": self.review_threshold,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "ended_at": self.ended_at,
            "paused": self.paused,
            "ended_manually": self.ended_manually,
            "side_flip": self.side_flip,
            "events": [asdict(e) for e in self.events],
            "pending": [asdict(p) for p in self.pending],
            "seen_event_ids": sorted(self._seen_event_ids),
            # resumo para listagens (não é usado ao recarregar)
            "summary": {
                "status": self.status,
                "sets": [[s["a"], s["b"]] for s in self.state()["sets"]],
                "sets_won": self.state()["sets_won"],
                "winner": self.state()["winner"],
            },
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Match:
        m = cls(
            team_a=d["team_a"],
            team_b=d["team_b"],
            rules=MatchRules.from_dict(d.get("rules")),
            first_server=d.get("first_server", "A"),
            team_a_side=d.get("team_a_side", "left"),
            review_threshold=d.get("review_threshold", 0.85),
            match_id=d["id"],
            created_at=d.get("created_at"),
            court=d.get("court"),
        )
        m.updated_at = d.get("updated_at", m.created_at)
        m.ended_at = d.get("ended_at")
        m.owner = d.get("owner")
        m.video = bool(d.get("video", True))
        m.paused = bool(d.get("paused", False))
        m.ended_manually = bool(d.get("ended_manually", False))
        m.side_flip = bool(d.get("side_flip", False))
        m.events = [PointEvent(**e) for e in d.get("events", [])]
        m.pending = [PendingReview(**p) for p in d.get("pending", [])]
        m._seen_event_ids = set(d.get("seen_event_ids", [])) | {e.id for e in m.events}
        return m
