"""Gravação de vídeo (clipes para o conjunto de dados; partida inteira)."""

from beach_referee.recording.clips import ClipRecorder
from beach_referee.recording.match_recorder import MatchRecorder
from beach_referee.recording.replay import ReplayBuffer

__all__ = ["ClipRecorder", "MatchRecorder", "ReplayBuffer"]
