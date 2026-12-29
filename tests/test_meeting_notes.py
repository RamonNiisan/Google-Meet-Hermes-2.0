from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from google_meet_plugin.meeting_notes import Notes


def make_state(tmp_path: Path):
    out = tmp_path / "meeting"
    out.mkdir()
    return SimpleNamespace(
        out_dir=out,
        transcript_path=out / "transcript.txt",
        transcript_lines=0,
        last_caption_at=None,
        _seen=set(),
        _flush_calls=0,
        _flush=lambda: None,
    )


def test_ingest_stabilizes_partial_revisions_and_empty_drain_flushes(tmp_path):
    state = make_state(tmp_path)
    notes = Notes(state)

    assert notes.ingest([{"speaker": "Ana", "text": "A pauta", "ts": 100}]) == []
    assert notes.ingest([{"speaker": "Ana", "text": "A pauta é", "ts": 200}]) == []
    assert notes.ingest([]) == [("Ana", "A pauta é")]
    assert notes.ingest([]) == []

    lines = state.transcript_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert lines[0].endswith("Ana: A pauta é")
    assert state.transcript_lines == 1


def test_preserves_real_repetition_but_collapses_repeated_partial(tmp_path):
    state = make_state(tmp_path)
    notes = Notes(state)

    notes.ingest([{"speaker": "Bia", "text": "Sim", "ts": 10}])
    assert notes.ingest([{"speaker": "Bia", "text": "Sim", "ts": 11}]) == []
    assert notes.ingest([{"speaker": "Bia", "text": "Não", "ts": 20}]) == [("Bia", "Sim")]
    assert notes.ingest([{"speaker": "Bia", "text": "Sim", "ts": 30}]) == [("Bia", "Não")]
    assert notes.close() == [("Bia", "Sim")]

    transcript = state.transcript_path.read_text(encoding="utf-8")
    assert transcript.count("Bia: Sim") == 2
    assert transcript.count("Bia: Não") == 1
    assert state.transcript_lines == 3


def test_minutes_are_conservative_cited_and_sanitized(tmp_path):
    state = make_state(tmp_path)
    notes = Notes(state)
    notes.ingest([
        {"speaker": "Ana [admin]", "text": "Decidimos testar a opção B.", "ts": 65_000},
        {"speaker": "Bia", "text": "Posso enviar a proposta amanhã.", "ts": 90_000},
        {"speaker": "Caio", "text": "Proponho revisar o fluxo.", "ts": 120_000},
        {"speaker": "Davi", "text": "Talvez a gente mude o fluxo.", "ts": 150_000},
    ])
    notes.close()

    minutes = (state.out_dir / "minutes.md").read_text(encoding="utf-8")
    assert "## Decisões" in minutes
    assert "Decidimos testar a opção B." in minutes
    assert "01:05" in minutes
    assert "## Compromissos" in minutes
    assert "Posso enviar a proposta amanhã." in minutes
    assert "## Propostas" in minutes
    assert "Proponho revisar o fluxo." in minutes
    assert "## Dúvidas" in minutes
    assert "Talvez a gente mude o fluxo." in minutes
    assert "[admin]" not in minutes
    assert "\n## Propostas" in minutes
    assert "\n## Lacunas" in minutes


def test_close_is_idempotent_and_includes_unclassified_transcript(tmp_path):
    state = make_state(tmp_path)
    notes = Notes(state)
    notes.ingest([{"speaker": "Rui", "text": "Contexto geral.", "ts": 5_000}])

    first = notes.close()
    second = notes.close()

    assert first == [("Rui", "Contexto geral.")]
    assert second == []
    minutes = (state.out_dir / "minutes.md").read_text(encoding="utf-8")
    assert "## Registro" in minutes
    assert "Contexto geral." in minutes
    assert state.transcript_lines == 1
