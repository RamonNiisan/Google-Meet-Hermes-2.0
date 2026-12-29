"""Presentation intent is not an instruction to turn the assistant's answer into slides."""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit, unquote


def plain(text):
    return ''.join(c for c in unicodedata.normalize('NFD',text.casefold())
                   if not unicodedata.combining(c)).strip(' ,.;:!?')


def refusal(text):
    return not text or bool(re.search(
        r'\b(?:nao (?:vou|posso|consigo|consegui|tenho|encontrei|foi possivel|e possivel|esta autorizado)|'
        r'fora do escopo|sem (?:acesso|permissao)|preciso (?:de |que )|possivel credencial|acesso negado|'
        r'permission denied|i (?:cannot|can.t))\b',plain(text)))


def intent(text):
    p=plain(text)
    if re.match(r'^(?:como|por que|quando|o que|qual|quem|me explique|explique)\b',p) and re.search(r'\b(?:apresent|compartilh|mostr)\w*',p):return 'help'
    if re.fullmatch(r'(?:proxima pagina|avance|volte|pagina anterior)',p):return 'scroll'
    if re.fullmatch(r'(?:ocultar|(?:pare|parar|para|encerre|interrompa|feche) (?:de )?(?:a |o )?(?:apresentacao|compartilhamento|apresentar|compartilhar)(?: a tela)?)',p):return 'stop'
    if re.search(r'\b(?:esta|ta|estava|voce esta|voce ficou) (?:apresentando|compartilhando|mostrando)\b',p):return 'status'
    if re.search(r'\b(?:nao|sem|nunca) (?:precisa |quero |e para |deve )?(?:abr|apresent|compartilh|exib|mostr|projet)\w*\b',p):return 'negative'
    if re.fullmatch(r'(?:rol[ea]|desca|suba|role a pagina|role a tela|scroll)(?: (?:para |pra )?(?:baixo|cima|a pagina|a tela))?',p):return 'scroll'
    if re.fullmatch(r'(?:apresent[ae]|mostr[ae]|exib[ae]|compartilh[ea])(?: (?:isso|aquilo|agora|aqui|na chamada|na reuniao|na tela|no meet|de novo|por favor))*|faca essa delegacao',p):return 'follow'
    if not re.search(r'\b(?:abr[ae]|abrir|apresent[ear]|apresentacao|mostr[ae]|exib[ai]|projet[ae]|compartilh[ea]|naveg[au]e?|acesse|compartilhar|mostrar|exibir)\w*\b',p):return None
    # An application or URL in a task does not by itself authorize projecting it.
    if not re.search(r'\b(?:apresent\w*|compartilh\w*|exib\w*|mostr\w*|projet\w*|na tela|ao vivo)\b',p):return None
    if re.search(r'\b(?:no|pelo|por|via) chat\b',p) and not re.search(
            r'\b(?:apresent\w*|exib\w*|na tela|ao vivo|compartilhe a (?:tela|aba|janela))\b',p):return None
    if 'https://' in p or 'http://' in p:return 'web'
    if re.search(r'\b(?:pasta|diretorio|explorador de arquivos|gerenciador de arquivos|thunar|janela|programa|aplicativo|app|excel|word|vs code|vscode|bloco de notas)\b',p):return 'window'
    if re.search(r'\b(?:arquivos?|documentos?|pdf|png|jpg|jpeg|docx|pptx|txt)\b',p) and 'https://' not in p:return 'document'
    if re.search(r'\b(?:navegador|browser|pagina|site|website|aba|url|chrome|youtube|wikipedia|link|https?)\b',p):return 'web'
    return None


def address(request,answer=''):
    # Only one literal URL or a resolver's first-line URL. Never pick an
    # arbitrary link from an error, a tool trace or a list of search results.
    urls=re.findall(r'https?://[^\s<>"\']+',request,re.I)
    if len(urls)>1:return None
    if urls:url=urls[0].rstrip('.,;!)')
    elif re.search(r'\byou ?tube$',plain(request)):url='https://www.youtube.com/'
    elif re.search(r'\bwikipedia$',plain(request)):url='https://pt.wikipedia.org/'
    elif not refusal(answer):url=answer.strip().splitlines()[0].strip()
    else:return None
    try:
        parts=urlsplit(url)
        if not re.fullmatch(r'https?://[^\s<>"\\]+',url,re.I) or not parts.hostname or parts.username is not None:
            return None
        _=parts.port
        if re.search(r'(?i)(?:^|[?&#;])(?:token|access_token|id_token|refresh_token|password|secret|auth|signature|api[_-]?key|session|code|x-amz-signature)=',unquote(url)):
            return None
    except ValueError:return None
    return url


def feedback(kind,ok,error=''):
    if ok:
        return {'web':'Estou apresentando a aba do navegador.', 'document':'Estou apresentando o arquivo autorizado.',
                'host':'Estou apresentando a janela do computador do Hermes.', 'window':'Estou apresentando a janela selecionada.', 'scroll':'Atualizei a página apresentada.',
                'stop':'Encerrei a apresentação. Continuo na chamada.', 'board':'Estou apresentando um quadro de texto.'}[kind]
    if error=='no_url':return 'Não identifiquei uma página pública segura. Qual é o link que devo apresentar?'
    if error=='no_file':return 'Não recebi o caminho do arquivo para apresentar.'
    if error=='document_unreadable':return 'Não consegui abrir o arquivo no caminho indicado.'
    if error=='unsupported_format':return 'Não consegui converter esse formato para exibição. Posso apresentar a janela do programa.'
    if error=='page_loaded_without_share':return 'A página abriu na aba de trabalho, mas não confirmei a apresentação no Meet.'
    if error=='presentation_timeout':return 'Não consegui confirmar a apresentação no Meet a tempo.'
    if error=='display_TimeoutError':return 'O controle de apresentação do Meet não respondeu a tempo.'
    if error=='source_lost':return 'Perdi a conexão com a aba de trabalho.'
    if error=='url_not_allowed':return 'O navegador de trabalho não abriu esse endereço.'
    if kind=='document' and error:return 'Abri o arquivo, mas não consegui confirmar a transmissão no Meet.'
    if error=='profile_disabled':return 'O perfil persistente está desativado. A aba pública continua disponível.'
    if error=='profile_busy':return 'O navegador do Hermes está em uso. Não tomei controle da sessão.'
    if error=='profile_unavailable':return 'Não encontrei um perfil de trabalho disponível no navegador do Hermes.'
    if error=='account_unverified':return 'Não confirmei a conta solicitada no navegador do Hermes. Não transmiti a página.'
    if error=='desktop_busy':return 'O desktop do Hermes está sob controle humano.'
    if kind in ('window','host'):return 'Não confirmei a janela no computador do Hermes.'
    return 'Não consegui confirmar a transmissão da página no Meet.' if kind=='web' else 'Não consegui confirmar a alteração na apresentação.'
