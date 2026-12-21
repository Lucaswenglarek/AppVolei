"""Estado central da aplicação (compartilhado entre rotas)."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from beach_referee.api.auth import AuthManager
from beach_referee.court import CalibrationError, CourtCalibration
from beach_referee.recording import ClipRecorder, MatchRecorder, ReplayBuffer
from beach_referee.referee import RefereeEngine
from beach_referee.scoring import Match
from beach_referee.storage import CourtRepository, MatchRepository, SettingsRepository
from beach_referee.validation.library import VideoLibrary
from beach_referee.video import CameraConfig, CameraManager, VideoSource, create_source
from beach_referee.vision.contact_log import ContactLog
from beach_referee.vision.factory import create_detector
from beach_referee.vision.interfaces import ContactEvent, RefereeDecision
from beach_referee.vision.pipeline import AnalysisPipeline
from beach_referee.vision.tracker import BallTracker
from beach_referee.vision.trajectories import TrajectoryRecorder

log = logging.getLogger(__name__)


class AppState:
    def __init__(
        self,
        data_dir: Path,
        source_factory: Callable[[CameraConfig], VideoSource] = create_source,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_repo = SettingsRepository(self.data_dir)
        self.auth = AuthManager(self.data_dir)  # Fase 6: senha de acesso ao painel
        self.courts = CourtRepository(self.data_dir)
        self.matches = MatchRepository(self.data_dir)
        self.settings: dict[str, Any] = self.settings_repo.load()
        self.camera = CameraManager(source_factory)
        self.lock = threading.RLock()
        self.version = 0
        self.match: Match | None = None
        self.court: CourtCalibration | None = None
        self._load_active_court()
        self._resume_last_match()
        # Fase 2: análise (detecção + rastreamento), trajetórias e clipes
        self.trajectories = TrajectoryRecorder(self.data_dir / "trajectories")
        self.clips = ClipRecorder(self.data_dir / "clips")
        self.detector_warning: str | None = None
        # Fase 3: contatos com a areia (registro + imagem para revisão)
        self.contacts = ContactLog(self.data_dir / "contacts")
        self.videos = VideoLibrary(self.data_dir)  # Fase 5: vídeos anotados e relatórios
        # Fase 4: decisões da arbitragem e o que aconteceu com cada uma
        self.decisions: deque[dict[str, Any]] = deque(maxlen=50)
        self.pipeline = self._build_pipeline()
        self.camera.add_frame_listener(self.clips.on_frame)
        # Fase 6: replay do lance (últimos segundos sempre em memória)
        self.replays = ReplayBuffer(self.data_dir / "replays")
        self.replays.enabled = bool(self.settings.get("replay_enabled", True))
        self.camera.add_frame_listener(self.replays.on_frame)
        self.match_recorder = MatchRecorder(self.data_dir / "videos")  # partida inteira
        self.camera.add_frame_listener(self.match_recorder.on_frame)

    # ----------------------------------------------------------------- acesso
    @property
    def match_id(self) -> str | None:
        m = self.match
        return m.id if m else None

    # ---------------------------------------------------------------- análise
    def _meta(self) -> dict[str, Any]:
        return {
            "court": self.court.name if self.court else None,
            "camera": self.camera.source.description if self.camera.source else None,
        }

    def _on_contact(self, event: ContactEvent, snapshot: np.ndarray | None) -> None:
        threshold = float(self.settings.get("review_threshold", 0.85))
        self.contacts.add(event, threshold, self._meta(), snapshot)
        self.bump()

    def _referee_context(self) -> dict[str, Any]:
        """De que lado está quem saca, segundo o placar (para conferir o saque visto)."""
        m = self.match
        if m is None:
            return {}
        s = m.state()
        server = s.get("server")
        return {"server_side": s["sides"].get(server) if server else None}

    def _on_decision(self, d: RefereeDecision) -> None:
        mode = self.settings.get("referee_mode", "assist")
        entry: dict[str, Any] = {"decision": d.to_dict(), "mode": mode, "team": None}
        with self.lock:
            m = self.match
            if mode == "off":
                entry.update(outcome="not_applied", note="Arbitragem automática desligada")
            elif m is None:
                entry.update(outcome="not_applied", note="Nenhuma partida em andamento")
            elif not m.video:
                entry.update(outcome="not_applied", note="Partida só com placar")
            elif m.status != "in_progress":
                entry.update(outcome="not_applied", note="Partida pausada ou encerrada")
            else:
                sides = m.state()["sides"]
                team = next((t for t, sd in sides.items() if sd == d.winner_side), None)
                entry["team"] = team
                item = self.contacts.get(d.contact_id)
                evidence = {
                    **d.to_dict(),
                    "snapshot_url": f"/api/vision/contacts/{d.contact_id}/snapshot"
                    if item and item.get("snapshot") else None,
                    "replay_id": self._request_replay(d, item),
                }
                try:
                    res = m.submit_decision(team, d.confidence, d.reason, d.id, evidence,
                                            force_review=(mode == "assist"))
                    entry["outcome"] = res
                    entry["replay_id"] = evidence["replay_id"]
                    self.matches.save(m.to_dict())
                except Exception as e:  # noqa: BLE001 - decisão nunca derruba a análise
                    entry.update(outcome="error", note=str(e))
            self.decisions.append(entry)
            self.contacts.annotate(d.contact_id, {"decision": {
                "id": d.id, "winner_side": d.winner_side, "team": entry["team"],
                "outcome": entry["outcome"], "confidence": d.confidence, "reason": d.reason,
            }})
            self.bump()

    def _request_replay(self, d: RefereeDecision, contact: dict[str, Any] | None) -> str | None:
        """Guarda o vídeo do lance (antes e depois do contato) para a revisão."""
        if not self.replays.enabled:
            return None
        try:
            return self.replays.request(
                contact.get("frame_seq") if contact else None,
                label=d.reason,
                point=tuple(contact["image_point"]) if contact and contact.get("image_point") else None,
                meta={"match_id": self.match_id, "decision_id": d.id, "contact_id": d.contact_id, "winner_side": d.winner_side,
                      "confidence": d.confidence},
                replay_id=f"replay-{d.id}",
            )
        except Exception:  # noqa: BLE001 - replay nunca impede a decisão
            log.exception("Falha ao pedir o replay")
            return None

    def _build_pipeline(self) -> AnalysisPipeline:
        detector, warn = create_detector(self.settings)
        self.detector_warning = warn
        pipe = AnalysisPipeline(
            detector,
            BallTracker(),
            self.trajectories,
            calibration_getter=lambda: self.court,
            meta_getter=self._meta,
            on_contact=self._on_contact,
            referee=RefereeEngine(context_getter=self._referee_context),
            on_decision=self._on_decision,
        )
        pipe.review_threshold = float(self.settings.get("review_threshold", 0.85))
        self.camera.add_frame_listener(pipe.on_frame)
        return pipe

    def rebuild_pipeline(self) -> None:
        """Troca o detector (ex.: clássico -> ONNX) mantendo o restante."""
        was_enabled = self.pipeline.enabled
        self.camera.remove_frame_listener(self.pipeline.on_frame)
        self.pipeline.stop()
        self.pipeline = self._build_pipeline()
        if was_enabled:
            self.pipeline.start()

    def set_analysis_enabled(self, enabled: bool) -> None:
        if enabled:
            self.pipeline.start()
        else:
            self.pipeline.stop()
        self.update_settings({"analysis_enabled": bool(enabled)})

    # ---------------------------------------------------------------- versão
    def bump(self) -> None:
        with self.lock:
            self.version += 1

    # ------------------------------------------------------------------ quadra
    def _load_active_court(self) -> None:
        name = self.settings.get("active_court")
        if not name:
            return
        data = self.courts.get(name)
        if not data:
            return
        try:
            self.court = CourtCalibration.from_dict(data)
        except (CalibrationError, KeyError, ValueError):
            log.warning("Calibração '%s' inválida; ignorando", name)

    def set_active_court(self, cal: CourtCalibration | None) -> None:
        with self.lock:
            self.court = cal
            self.settings["active_court"] = cal.name if cal else None
            self.settings_repo.save(self.settings)
            self.bump()

    # ----------------------------------------------------------------- partida
    def _resume_last_match(self) -> None:
        """Retoma a última partida não encerrada (ex.: após queda de energia)."""
        for data in self.matches.list():
            if data.get("summary", {}).get("status") != "finished":
                try:
                    self.match = Match.from_dict(data)
                    log.info("Partida %s retomada", self.match.id)
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao retomar partida %s", data.get("id"))
                break

    def match_changed(self) -> None:
        """Vídeo e replay não passam de uma partida para outra. Chamar sem segurar `lock`."""
        self.match_recorder.stop_unless(self.match_id)
        self.replays.cut()

    def owner_of(self, match_id: str | None) -> str | None:
        """Conta dona da partida; None: do administrador (ou partida que não existe mais)."""
        m = self.match
        if m is not None and m.id == match_id:
            return m.owner
        return (self.matches.get(match_id) or {}).get("owner") if match_id else None

    def delete_match(self, match_id: str) -> bool:
        """Apaga a partida com os vídeos e replays dela."""
        with self.lock:
            current = self.match is not None and self.match.id == match_id
            if current:
                self.match = None
        if current:
            self.match_changed()
        self.match_recorder.delete_of(match_id)
        self.replays.delete_of(match_id)
        with self.lock:
            ok = self.matches.delete(match_id)
            self.bump()
        return ok

    def save_match(self) -> None:
        with self.lock:
            if self.match is not None:
                self.matches.save(self.match.to_dict())
            self.bump()

    # ------------------------------------------------------------- settings
    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            for k, v in patch.items():
                if isinstance(v, dict) and isinstance(self.settings.get(k), dict):
                    self.settings[k].update(v)
                else:
                    self.settings[k] = v
            self.settings_repo.save(self.settings)
            self.bump()
            if "review_threshold" in patch and hasattr(self, "pipeline"):
                self.pipeline.review_threshold = float(self.settings["review_threshold"])
            return self.settings

    # ---------------------------------------------------------------- vídeo
    def render_frame(
        self, image: np.ndarray, overlay: bool, max_width: int | None, quality: int
    ) -> bytes:
        img = image.copy() if overlay else image
        if overlay and self.pipeline.enabled:
            try:
                self.pipeline.draw(img, bool(self.settings.get("show_candidates", True)))
            except Exception:  # noqa: BLE001
                log.debug("Falha ao desenhar análise", exc_info=True)
        if overlay and self.court is not None:
            h, w = img.shape[:2]
            try:
                cal = self.court.scaled_to(w, h)
                lines = cal.overlay_lines(grid_step=0)
                thick = max(2, w // 640)
                for (a, b) in lines["outline"]:
                    cv2.line(img, tuple(map(int, a)), tuple(map(int, b)), (0, 255, 255), thick, cv2.LINE_AA)
                for (a, b) in lines["net"]:
                    cv2.line(img, tuple(map(int, a)), tuple(map(int, b)), (255, 255, 255), thick, cv2.LINE_AA)
            except Exception:  # noqa: BLE001
                log.debug("Falha ao desenhar sobreposição", exc_info=True)
        if max_width and img.shape[1] > max_width:
            h, w = img.shape[:2]
            img = cv2.resize(img, (max_width, int(h * max_width / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        if not ok:
            raise RuntimeError("Falha ao codificar JPEG")
        return buf.tobytes()

    def placeholder_frame(self, text: str) -> bytes:
        img = np.full((360, 640, 3), 32, np.uint8)
        cv2.putText(img, text[:48], (24, 190), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", img)
        return buf.tobytes()
