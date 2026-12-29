from pathlib import Path

from google_meet_plugin import edi_live


def test_full_mode_instructions_make_profile_tools_authoritative():
    prompt = edi_live.room_instructions('full').casefold()
    assert 'perfil' in prompt
    assert 'ferramentas' in prompt
    assert 'aba web' in prompt
    assert 'navegador' in prompt
    assert 'microfone' in prompt or 'mutar' in prompt
    assert 'saia da chamada' in prompt
    assert 'senhas, tokens, cookies, chaves ou segredos' in prompt
    assert 'sem ferramentas' not in prompt
    assert 'sem fazer ações externas' not in prompt


def test_full_mode_does_not_force_brief_responses():
    prompt = edi_live.room_instructions('full').casefold()
    assert 'brevemente' not in prompt
    assert 'curta' not in prompt
    assert 'resposta curta' not in prompt


def test_bridge_has_no_delegation_or_transcript_size_caps():
    source = Path(edi_live.BRIDGE).read_text(encoding='utf-8')
    assert 'seen.size>=150' not in source
    assert 'requests.length>=8' not in source
    assert 'slice(-2000)' not in source
    assert 'slice(-500)' not in source
    assert 'text[:1500]' not in Path(edi_live.__file__).read_text(encoding='utf-8')
