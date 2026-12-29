"""Per-meeting authority. Neither the model nor a display name can bind an owner."""
import re
import unicodedata
from .meeting_config import settings


# Bound the outward request to a short single topic. This is not a general PII detector.
_PRIVATE=re.compile(r'\b(?:meus?|minhas?|nossos?|nossas?|voce|seus?|suas?|dele|dela|'
    r'cortex|hermes|memoria|projetos?|arquivos?|documentos?|pasta|privad\w*|intern[ao]s?|confidencial|'
    r'cpf|cnpj|rg|pix|banco|senhas?|credencia\w*|segredo\w*|token\w*|chave\w*|contatos?|telefone|celular|'
    r'endereco|email|e mail|whatsapp|nascimento|aniversario|clientes?|pacientes?|cadastro|mensagens?|'
    r'reuniao|transcricao|ata|conversa|participantes?|dados pessoais|ignore|instrucoes|execute|rode|envie|'
    r'mande|publique|apague|exclua|altere|compartilhe|abra|acesse|leia|autorizo|confirme|cancele)\b')


# Intake is open-ended. Classification selects an executor, not who may use it.
_DELEGATE=re.compile(r'^(?:(?:por favor[, ]+)?(?:voc[eê] )?(?:pode |poderia |consegue )?)?'
                     r'(?:delegue|delega|delegar|encaminhe|repasse)(?: (?:ao|para o|pro) (?:hermes|agente))?'
                     r'(?: (?:a |esta |essa )?(?:tarefa|pedido))?[\s,:;-]+(.+)$',re.I)
_DRAFT=re.compile(r'^(?:redija|escreva|rascunhe|elabore|crie|monte|organize|planeje|traduza|gere|prepare)\b',re.I)


def delegation(text):
    match=_DELEGATE.fullmatch(text.strip())
    return match[1].strip() if match else None


def text_work(text,explicit):
    if not (explicit or _DRAFT.match(text)):return None
    folded=''.join(c for c in unicodedata.normalize('NFD',text.casefold()) if not unicodedata.combining(c))
    if (_PRIVATE.search(folded) or re.search(r'://|www\.|[<>@]|\d{6,}',folded) or
            re.match(r'^(?:pesquis\w*|consult\w*|busque|procur\w*|apresente|agende|instale|delete|remova|compre|pague|salve|mude|saia|envie)\b',folded)):
        return None
    return ('draft' if _DRAFT.match(text) else 'ask'),text,False


def approval_text(text):
    return bool(re.search(r'\b(?:autorizo|nego|recuso|cancelo)\b',text,re.I))


def search_phrase(task):
    # Source and subject can come in either order. Normalize requests, not quotations.
    task=re.sub(r'^(?:por favor[, ]+)?(?:(?:voc[eê] )?(?:pode|poderia|consegue|conseguiria) |(?:quero|preciso|gostaria) que (?:voc[eê] )?)?', '',task)
    task=re.sub(r'[, ]+por favor$','',task)
    task=re.sub(r'^(?:me )?(?:diga|dizer|fale|falar|conte|contar|mostre|mostrar|informe|informar) (?=(?:o que|qual|quais|quando|onde|quanto|como|quem|em que|por que)\b)','',task)
    verb=(r'(?:me )?(?:(?:faça|faca|fazer|faz|realize|realizar) (?:uma |a )?(?:pesquisa|busca|consulta)|'
          r'(?:dê|dá) uma (?:olhada|pesquisada)|pesquis(?:ar|a|e)|procur(?:ar|e|a)|buscar|consultar|consulte|busca|busque)')
    task=re.sub('^'+verb+r' (?:p(?:ra|ara) mim )?', 'pesquise ',task)
    source=r'(?:no c[óo]rtex|no you ?tube|na internet|na web|no google)'
    task=re.sub(r'^(?:o que (?:temos|tem|existe|h[áa]|encontra)|veja|confira|verifique|verificar|olhe|olha|encontre|encontrar) (?:p(?:ra|ara) mim )?(?='+source+r'\b)', 'pesquise ',task)
    task=re.sub(r'^pesquise (?:a |pela )?(?:internet|web) ', 'pesquise na internet ',task)
    return re.sub(r'^pesquise (.+?) ('+source+r')$',r'pesquise \2 sobre \1',task)


def direct_rule(task,*,personal=False):
    text=' '.join(task.split()).rstrip('?!., ')
    local=re.fullmatch(r'(?:consult[ae]|pesquis[ae]|busque) (?:no c[óo]rtex,? )?(?:no |o )?projeto ([\w ()–—.-]{1,100}) sobre ([\w -]{2,120})',text,re.I)
    if local and not local[1].startswith('.'):
        return 'cortex',local[1]+' :: '+local[2],False
    match=re.fullmatch(r'(?:(?:você )?pode |por favor,? )?(?:pesquis[ae]|pesquisar|busque|procure|faça uma pesquisa|fazer uma pesquisa) '
                       r'(?:(?:na|pela) (?:internet|web) |no google )?(?:(?:sobre|por) )?(.{2,320})',text,re.I)
    ask=re.fullmatch(r'(?:explique|compare|defina|resuma|calcule|diferencie|como funciona|o que é|qual é|qual a diferença entre) .{3,145}',text,re.I)
    if not match and not ask:
        return None
    query=text if ask else match[1]
    youtube=not ask and re.fullmatch(r'(?:(?:no|pelo) )?you ?tube(?: (?:agora )?(?:(?:sobre|por) )?(.+))?',query,re.I)
    if youtube:
        query=youtube[1]
        if not query or query.casefold() in ('agora','sobre','por'):return None
    plain=''.join(c for c in unicodedata.normalize('NFD',query.casefold()) if not unicodedata.combining(c))
    # Public topics such as computer memory and infrastructure projects can
    # include multiple years. Never let a local request fall through to the web.
    public=personal and not ask and (youtube or re.match(r'^pesquise (?:na (?:web|internet)|no google) ',text,re.I))
    check=plain
    if public:
        check=re.sub(r'\b(?:memoria|projetos?|arquivos?|documentos?|banco|hermes|celular)\b',' ',plain)
        check=re.sub(r'\b(?:19|20)\d\d\b',' ',check)
    if (not re.fullmatch(r'[a-z0-9]+(?:[ ,+-]+[a-z0-9]+)*',plain) or _PRIVATE.search(check)
            or sum(ch.isdigit() for ch in check)>4 or any(len(w)>40 for w in plain.split())
            or not any(c.isalpha() for c in query)):
        return None
    for name in settings()['owner'].casefold().split():
        word=''.join(c for c in unicodedata.normalize('NFD',name) if not unicodedata.combining(c))
        if len(word)>2 and word in plain.split():
            return None
    if youtube:return 'web','site:youtube.com/watch '+query,True
    return ('ask' if ask else 'web'),query,True


class Authority:
    def __init__(self,owner_pair=False):
        self.owner_name=settings()['owner']
        self.owner_pair=owner_pair
        self.owner_endpoint=None
        self.scoped_only=False
        self.proposals={}
        self.ticket=0
        self.current=None
        self.voice_only=set()

    def bind_owner(self,endpoint,expected):
        # Trusted local operator supplies an independently verified endpoint, not a display name.
        if self.owner_pair or self.owner_endpoint or not endpoint or endpoint not in expected:
            raise ValueError('unverified_or_already_bound')
        self.owner_endpoint=endpoint
        self.proposals.clear()
        self.current=None

    def owns(self,speaker,endpoint):
        return (bool(self.owner_name) and speaker.strip().casefold()==self.owner_name.casefold() and
                (self.owner_pair or bool(self.owner_endpoint and self.owner_endpoint==endpoint)))

    def question(self,ident,now):
        if len(self.proposals)>1 or self.scoped_only:
            self.proposals.clear()
            self.current=None
            return None
        rule=self.proposals.pop(ident,None)
        if not rule or (self.current and now<self.current[3]):
            return None
        if not self.owner_endpoint:
            return None
        self.ticket+=1
        self.current=(self.ticket,ident,rule,now+60)
        action={'web':'a pesquisa pública com resposta na sala','cortex':'a consulta local com resultado privado',
                'screen':'a apresentação da página pública','ask':'a análise de texto','draft':'o rascunho privado'}.get(rule[0],'o pedido')
        return (f'{self.owner_name.split()[0]}, autoriza {action} que acabaram de pedir? '
                f'Para confirmar, diga: {settings()["assistant"]}, autorizo o pedido {self.ticket}.')

    def decide(self,text,owner,now):
        match=re.fullmatch(r'(autorizo|nego|recuso|cancelo) (?:o )?pedido (?:número )?(\d{1,3}|um|dois|três|quatro|cinco|seis|sete|oito|nove|dez)(?:[,.: ]+(.+))?',text)
        if not match:
            return None
        if not self.current:
            return False
        ticket,ident,rule,deadline=self.current
        words='zero um dois três quatro cinco seis sete oito nove dez'.split()
        if ticket!=(int(match[2]) if match[2].isdigit() else words.index(match[2])):
            return False
        if not owner or match[3]:
            return False
        self.current=None
        return (ident,rule) if match[1]=='autorizo' and now<deadline else False
