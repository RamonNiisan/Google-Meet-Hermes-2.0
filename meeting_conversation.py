"""Public conversational style, addressee hints and room-only link references."""
import re
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress

from hermes_constants import get_hermes_home
from . import meeting_targets as targets


def voice_style():
    # Project onto a vocabulary, never pass private instructions or raw lines to Live.
    path=Path(get_hermes_home())/'SOUL.md'
    try:
        if path.is_symlink() or not path.is_file():return ''
        lines=path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError,UnicodeError):return ''
    style=[];section=False
    for line in lines:
        clean=line.strip().strip('-* ').replace('**','').lower()
        if line.lstrip().startswith('#'):
            section=bool(re.match(r'^#+\s*(?:tone|voice|personality|communication|vibe|tom|estilo|comunicação|personalidade)\b',clean))
            continue
        if section or re.match(r'^(?:idioma e tom base|natureza|tom(?: de voz)?|jeito de falar|personalidade|humor|voice|tone|style|personality|communication style|voz própria)\b',clean):
            style.append(clean)
    words=' '.join(style)
    allowed=('direta direto perspicaz confiável proativa proativo lógica empática empático paciente acolhedora acolhedor '
             'curiosa curioso concisa conciso humor serena sereno informal formal analítica analítico objetiva objetivo '
             'calma calmo leve didática didático pragmática pragmático gentil calorosa caloroso irônica irônico '
             'direct concise warm witty playful curious empathetic patient friendly professional thoughtful practical relaxed').split()
    traits=[x for x in allowed if re.search(r'\b'+x+r'\b',words)]
    if 'ironia seca' in words or 'dry humor' in words:traits.append('ironia seca só quando couber')
    return (' Estilo de voz do perfil: '+', '.join(traits)+'.') if traits else ''


def direction(text,addressed):
    p=targets.plain(text)
    if re.fullmatch(r'(?:nao[, ]+)?nao (?:era|foi) (?:pra|para|com) voce(?:[, ]+(?:eu )?(?:estava|tava) falando com outr[ao](?: pessoa)?)?',p):return 'dismiss'
    if (re.search(r'\b(?:ignore|ignora|desconsidere|desconsidera|esqueca|cancele)\b',p)
        and re.search(r'\b(?:esse pedido|este pedido|o pedido anterior|falando com outr[ao]|nao (?:era|foi) (?:para|pra|com) voce)\b',p)):
        return 'dismiss'
    if addressed:return 'direct'
    if re.search(r'^(?:eu )?(?:nao (?:foi|era) (?:para|pra|com) voce|(?:estava|tava|estou|to) falando com outr[ao])\b',p):return 'aside'
    if re.search(r'\b(?:me ajudar (?:num|em um|com um) teste|fazer um teste comigo)\b.*\bentrar (?:numa|em uma|na) (?:reuniao|chamada|meeting)\b',p):return 'aside'
    # A vocative for somebody else, not discourse markers or ordinary action verbs.
    if re.match(r'^(?!(?:agora|certo|ok|sim|nao|entao|obrigad[ao]|por favor|olha|beleza|bom|primeiro|depois|confira|abra|busque|pesquise|verifique)\b)[a-z]+,\s+(?:voce|abra|mostre|pegue|faca|pode|mande|venha|entra|entre|veja|me ajuda)\b',p):return 'aside'
    return 'context'


def visual(text):
    return bool(re.search(r'\b(?:navegador|aba|site|github|youtube|shorts|pagina|recaptcha|na tela|janela|clique|role|apresent\w*|exib[ae])\b',targets.plain(text)))


def pure_view(text):
    p=targets.plain(text)
    return visual(text) and not re.search(r'\b(?:pesquis\w*|analis\w*|resum\w*|expli\w*|compar\w*|leia|relatorio|escrev\w*|quanto|quando|por que|qual|envie|procure|calcule|traduza|busque|encontre)\b',p)


def chat_reference(text):
    p=targets.plain(text)
    return ('chat' in p and re.search(r'\b(?:link|url|endereco)\b',p) and
            re.search(r'\b(?:abr[ae]|abrir|apresent\w*|exib[ae]|mostr[ae]|acesse|navegue)\b',p) and
            not re.search(r'\b(?:nao|nunca|sem|como|porque|por que)\b|https?://',p))


def links_in(text):
    links=[]
    for candidate in re.findall(r'https?://[^\s<>"\']+',text,re.I):
        url=targets.address(candidate)
        if not url:continue
        host=urlsplit(url).hostname.rstrip('.').lower()
        if '.' not in host or host.endswith(('.local','.internal','.localhost')):continue
        try:
            if not ipaddress.ip_address(host).is_global:continue
        except ValueError:pass
        if url not in links:links.append(url)
    return links


def acknowledge(text,n):
    p=targets.plain(text)
    if re.search(r'\b(?:pesquis\w*|busque|procure|consult\w*)\b',p):
        options=('Vou pesquisar.','Vou conferir as fontes.','Vou buscar essa informação.')
    elif visual(text):options=('Vou abrir aqui.','Vou verificar a apresentação.','Vou conferir na tela.')
    else:options=('Vou verificar.','Vou cuidar disso.','Vou conferir aqui.')
    return options[n%len(options)]


def feedback(kind,shown,error,answer):
    # Keep transport metadata in private receipts, not in every utterance.
    if not shown:
        if not error and answer and targets.refusal(answer):return answer
        return targets.feedback(kind,False,error)
    answer=re.sub(r'(?i)(?:[.;]\s+|^)(?:não (?:confirmei|consigo confirmar|tenho medição)|sem confirmação)\b[^.?!]*(?:recepção|participantes|destino)[^.?!]*[.]?$', '.',answer).strip()
    if answer and answer!='.' and answer!=targets.address('',answer):return answer
    return targets.feedback(kind,True)
