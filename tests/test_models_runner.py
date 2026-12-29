from __future__ import annotations

import json

import pytest


def test_parse_switch_portuguese_aliases():
    from google_meet_plugin.meeting_models import parse_switch

    assert parse_switch('mude o modelo para Astra') == 'Astra'
    assert parse_switch('volte para o Luna') == 'Luna'
    assert parse_switch('troque para Astra, por favor') == 'Astra'
    assert parse_switch('agora fale sobre Astra') is None


def test_parse_switch_rejects_unknown_alias():
    from google_meet_plugin.meeting_models import parse_switch

    assert parse_switch('mude o modelo para Orion') is None


def test_runner_switch_returns_canonical_and_rejects_unknown():
    from google_meet_plugin.meeting_runner import Runner

    runner = Runner()
    try:
        assert runner.model == 'gpt-6-luna-900k'
        assert runner.switch('Astra') == 'gpt-6.3-astra'
        assert runner.model == 'gpt-6.3-astra'
        with pytest.raises(ValueError):
            runner.switch('other')
    finally:
        runner.close()


def test_runner_pins_model_for_each_task_and_allows_ask_without_tools(monkeypatch):
    from google_meet_plugin.meeting_runner import Runner

    runner = Runner()
    seen = []
    monkeypatch.setattr(runner, 'process', lambda argv, text, timeout: seen.append(json.loads(text)) or '{"answer":"ok"}')
    try:
        assert runner('ask', 'Responda apenas com uma saudação.') == {'answer': 'ok'}
        assert seen[-1] == {'kind': 'ask', 'payload': 'Responda apenas com uma saudação.', 'model': 'gpt-6-luna-900k'}
        runner.switch('Astra')
        runner('draft', 'rascunho')
        assert seen[-1]['model'] == 'gpt-6.3-astra'
    finally:
        runner.close()


def test_complete_uses_pinned_model_high_effort_and_no_tools(monkeypatch):
    from types import SimpleNamespace
    from google_meet_plugin import meeting_runner as worker

    calls = []
    monkeypatch.setattr(worker, '_llm_call', lambda **kwargs: calls.append(kwargs) or SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=' resposta '))]))
    assert worker.complete('instr', 'payload', model='gpt-6-luna-900k') == 'resposta'
    assert calls[0]['model'] == 'gpt-6-luna-900k'
    assert calls[0]['reasoning_config'] == {'effort': 'high'}
    assert calls[0]['tools'] is None
    assert calls[0]['provider'] == 'openai-codex'


def test_execute_ask_is_plain_text_only(monkeypatch):
    from google_meet_plugin import meeting_runner as worker

    got = []
    monkeypatch.setattr(worker, 'complete', lambda instruction, data, model: got.append((instruction, data, model)) or 'oi')
    assert worker.execute('ask', 'olá', 'gpt-6-luna-900k') == {'kind': 'ask', 'answer': 'oi'}
    assert got == [('Responda em português, diretamente ao pedido do usuário. Converse sem ferramentas. Não prometa nem alegue início, delegação ou execução de ações e não acrescente dados pessoais ou contexto de perfil do agente.', 'olá', 'gpt-6-luna-900k')]
