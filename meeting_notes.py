"""Conservative, local meeting transcript and minutes writer."""

from __future__ import annotations

import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .meet_bot import _BotState


_MARKDOWN = re.compile(r"[\[\]`*_#|>\\{}]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def _clean(value: object, fallback: str = "") -> str:
    text = _CONTROL.sub(" ", str(value or ""))
    text = _MARKDOWN.sub("", text)
    return " ".join(text.split()) or fallback


def _timestamp(ms: object) -> str:
    try:
        seconds = max(0, int(float(ms) / 1000))
    except (TypeError, ValueError, OverflowError):
        return ""
    if seconds > 1_000_000_000:
        try:
            return datetime.fromtimestamp(seconds,ZoneInfo('America/Sao_Paulo')).strftime('%H:%M:%S')
        except (OverflowError,OSError,ValueError):
            return ''
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class Notes:
    """Stabilize caption snapshots and persist transcript plus cited minutes.

    A changed caption (or speaker) closes the prior snapshot. An empty drain is
    treated as a silence boundary and closes the latest snapshot.
    """

    def __init__(self, state: _BotState):
        self.state = state
        self._pending: tuple[str, str, str] | None = None
        self._records: list[tuple[str, str, str]] = []
        self._closed = False
        self._gaps: list[str] = []
        path = getattr(state, 'transcript_path', state.out_dir / 'transcript.txt')
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        os.close(fd)

    def ingest(self, entries: list[dict]) -> list[tuple[str, str]]:
        if self._closed:
            return []
        stable: list[tuple[str, str]] = []
        if not entries:
            self._finish_pending(stable)
            return stable
        for entry in entries:
            if not isinstance(entry, dict):
                self._gaps.append("Uma entrada de legenda inválida foi ignorada.")
                continue
            speaker = _clean(entry.get("speaker"), "Desconhecido")
            text = _CONTROL.sub(' ', str(entry.get('text') or '')).strip()
            stamp = _timestamp(entry.get("ts"))
            if not text:
                self._gaps.append("Uma legenda vazia ou ilegível foi ignorada.")
                continue
            if not stamp:
                self._gaps.append("Uma legenda chegou sem timestamp válido.")
            if entry.get('stable') is True:
                self._finish_pending(stable)
                self._pending = (speaker, text, stamp)
                self._finish_pending(stable)
                continue
            if self._pending is None:
                self._pending = (speaker, text, stamp)
            elif speaker == self._pending[0] and text.startswith(self._pending[1]):
                # Meet emits cumulative snapshots while a caption is still forming.
                self._pending = (speaker, text, stamp or self._pending[2])
            else:
                self._finish_pending(stable)
                self._pending = (speaker, text, stamp)
        return stable

    def _finish_pending(self, stable: list[tuple[str, str]]) -> None:
        if self._pending is None:
            return
        speaker, text, stamp = self._pending
        self._pending = None
        self._records.append((speaker, text, stamp))
        stable.append((speaker, text))
        path = getattr(self.state, "transcript_path", self.state.out_dir / "transcript.txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        clock = stamp or datetime.now(ZoneInfo('America/Sao_Paulo')).strftime('%H:%M:%S')
        with open(path, 'a', encoding='utf-8', opener=lambda p, f: os.open(p,f|os.O_NOFOLLOW,0o600)) as stream:
            stream.write(f"[{clock}] {speaker}: {text}\n")
        self.state.transcript_lines = int(getattr(self.state, "transcript_lines", 0)) + 1
        self.state.last_caption_at = time.time()
        flush = getattr(self.state, "_flush", None)
        if callable(flush):
            flush()

    @staticmethod
    def _kind(text: str) -> str:
        lowered = text.casefold()
        if re.search(r'\b(não|nunca|nem|se|caso|ainda falta|sem decisão|cancelamos|revogamos)\b',lowered):
            return 'Registro'
        if "?" in text or re.search(r"\b(?:talvez|não sei|tenho dúvida|a dúvida|será que)\b", lowered):
            return "Dúvidas"
        if re.search(r"\b(?:decidimos|ficou decidido|aprovamos|vamos seguir com|a decisão é)\b", lowered):
            return "Decisões"
        if re.search(r"\b(?:proponho|proposta|sugiro|que tal|poderíamos|podemos considerar)\b", lowered):
            return "Propostas"
        if re.search(r"\b(?:vou |vamos |me comprometo|ficarei responsável)\b", lowered):
            return "Compromissos"
        return "Registro"

    def close(self) -> list[tuple[str, str]]:
        if self._closed:
            return []
        stable: list[tuple[str, str]] = []
        self._finish_pending(stable)
        sections = ("Decisões", "Propostas", "Compromissos", "Dúvidas", "Registro")
        grouped: dict[str, list[str]] = {name: [] for name in sections}
        for speaker, text, stamp in self._records:
            citation = f"[{stamp}] " if stamp else "[horário não registrado] "
            grouped[self._kind(text)].append(f"- {citation}**{speaker}:** {_clean(text)}")
        lines = ["# Ata da reunião — candidatos para revisão", "", "Horários de Brasília. Sem atribuição automática de responsabilidade ou prazo.", "", "## Decisões"]
        for section in sections:
            if section != "Decisões":
                lines.extend(["", f"## {section}"])
            lines.extend(grouped[section] or ["- Nenhum registro explícito."])
        lines.extend(["", "## Lacunas", "- Legendas automáticas podem omitir falas ou registrar trechos parciais; esta ata não presume conteúdo ausente."])
        lines.extend(f"- {gap}" for gap in dict.fromkeys(self._gaps))
        if not self._records:
            lines.append('- Nenhuma fala recebida. Não é prova de silêncio.')
        if getattr(self.state,'caption_error',None):
            lines.append('- A captura foi interrompida ou não pôde ser verificada.')
        out_dir = self.state.out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        with open(out_dir/'minutes.md','w',encoding='utf-8',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as f:
            f.write('\n'.join(lines)+'\n')
        self._closed = True
        return stable
