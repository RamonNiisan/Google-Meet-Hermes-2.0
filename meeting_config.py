"""Profile-local bootstrap and explicit, detached room launch. No cookies exported."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from hermes_constants import get_hermes_home
from utils import atomic_json_write


def path():
    return Path(get_hermes_home()).resolve()/'meet2'/'identity.json'


def checked(email,owner,assistant):
    if not re.fullmatch(r'[A-Za-z0-9._+\-]{1,64}@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}',email):
        raise ValueError('invalid_google_email')
    for name in (owner,assistant):
        if not re.fullmatch(r"[^\W\d_][\w .'’\-]{0,55}",name) or name.strip()!=name or name.casefold() in ('you','você','desconhecido'):
            raise ValueError('invalid_display_name')
    if owner.casefold()==assistant.casefold() or len(assistant)>18:
        raise ValueError('choose_distinct_names')
    return dict(email=email.lower(),owner=owner,assistant=assistant)


def personal_browser_enabled():
    # Consent to using a personal browser is not consent to projecting its tabs.
    try:
        from hermes_cli.config import load_config
        return load_config().get('browser',{}).get('use_real_profile') is True
    except Exception:return False


def profile_name():
    # Only an explicit, short name field. The operator's configured alias wins.
    soul=Path(get_hermes_home())/'SOUL.md'
    try:
        if soul.is_file() and not soul.is_symlink():
            for line in soul.read_text(encoding='utf-8-sig').splitlines():
                match=re.fullmatch(r"(?:nome|name|agent name):\s*([^\W\d_][\w .’'-]{0,17}?)(?:\s+\([^()]*\))?",line.strip().strip('-* ').replace('**',''),re.I)
                if match and match[1].lower() not in ('you','você','desconhecido'):return match[1].strip()
    except (UnicodeError,OSError):pass
    return 'EDI'


def settings():
    p=path()
    if p.resolve()!=p or p.is_symlink():
        raise ValueError('unsafe_identity_path')
    if not p.exists():
        return dict(email='',owner='',assistant=profile_name())
    for item in (p.parent,p):
        if item.stat().st_uid!=os.getuid() or item.stat().st_mode & 0o077:
            raise ValueError('unsafe_identity_permissions')
    if not p.is_file() or p.stat().st_size>2048:
        raise ValueError('invalid_identity')
    return checked(**json.loads(p.read_text(encoding='utf8')))


def save(email,owner,assistant):
    value=checked(email,owner,assistant)
    p=path()
    p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if p.resolve()!=p or p.parent.stat().st_uid!=os.getuid() or p.parent.stat().st_mode & 0o077:
        raise ValueError('unsafe_identity_directory')
    atomic_json_write(p,value)
    p.chmod(0o600)
    if settings()!=value:
        raise ValueError('identity_not_saved')


def live_pool_enabled():
    p=path().with_name('live-pool.json')
    if not p.exists() and not p.is_symlink():
        return False
    if (p.resolve()!=p or not p.is_file() or p.stat().st_uid!=os.getuid()
        or p.stat().st_mode & 0o077 or p.stat().st_size>2048):
        raise ValueError('unsafe_pool_preferences')
    identity=settings()
    return bool(identity['email']) and json.loads(p.read_text(encoding='utf8'))==identity


def set_live_pool(enabled):
    p=path().with_name('live-pool.json')
    identity=settings()
    if not identity['email'] or p.resolve()!=p or p.is_symlink():
        raise ValueError('configure_private_identity_first')
    if enabled:
        atomic_json_write(p,identity)
        p.chmod(0o600)
    else:
        p.unlink(missing_ok=True)
    if live_pool_enabled()!=enabled:
        raise ValueError('pool_preference_not_saved')


def chrome():
    for name in ('google-chrome-stable','google-chrome','chromium','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'):
        if found:=shutil.which(name):
            return found
    raise ValueError('install_google_chrome')


def login():
    from . import edi_live as live, process_manager as pm
    if not settings()['email'] or pm.status().get('alive'):
        return {'ok':False,'error':'configure_first_or_stop_meeting'}
    if sys.platform.startswith('linux') and not (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')):
        return {'ok':False,'error':'run_login_in_trusted_graphical_desktop_on_this_host'}
    base=Path(get_hermes_home()).resolve()/'bot-desktop'/'edi-google'
    if base.resolve()!=base:
        raise ValueError('unsafe_profile')
    base.mkdir(mode=0o700,parents=True,exist_ok=True)
    if base.stat().st_uid!=os.getuid() or base.stat().st_mode & 0o077:
        raise ValueError('unsafe_profile')
    (base/'Default').mkdir(mode=0o700,exist_ok=True)
    print('Entre apenas na conta dedicada. Feche o Chrome ao terminar. Não cole senhas no terminal.',flush=True)
    subprocess.run([chrome(),'--user-data-dir='+str(live.profile()),'--profile-directory=Default',
                    '--no-first-run','--no-default-browser-check',live.ORIGIN+'/?hl=en'],check=True)
    return verify()


def verify():
    from . import edi_live as live, process_manager as pm
    if not settings()['email'] or pm.status().get('alive'):
        return {'ok':False,'error':'configure_first_or_stop_meeting'}
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx=live.open_profile(pw)
        try:
            live.verify_home(ctx.new_page())
        finally:
            ctx.close()
    return {'ok':True,'accountVerified':True,'joined':False}


def select_room_tools(requested,enabled,servers):
    # Only bundles chosen outside the meeting AND enabled on the serving CLI.
    if not isinstance(requested,list) or len(requested)>32:raise ValueError('invalid_room_tools')
    selected=[]
    for name in requested:
        if (not isinstance(name,str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}',name)
                or name in ('all','terminal','file','code_execution','browser','delegation','hermes','hermes-cli')
                or name not in {'web','cerebro'} and name not in servers):
            raise ValueError('invalid_room_tools')
        if name in enabled and name not in selected:selected.append(name)
    if not selected:raise ValueError('no_enabled_room_tools')
    return tuple(selected)


def room_toolsets():
    from hermes_cli.config import load_config_readonly
    from tools.toolsets import _get_platform_tools, TOOLSETS
    cfg=load_config_readonly() or {}
    file=path().with_name('room-tools.json')
    requested=['web']
    if file.is_symlink():raise ValueError('unsafe_room_tools')
    if file.exists():
        if (file.resolve()!=file or not file.is_file() or file.stat().st_size>4096 or
                any(p.stat().st_uid!=os.getuid() or p.stat().st_mode & 0o022 for p in (file,file.parent))):
            raise ValueError('unsafe_room_tools')
        requested=json.loads(file.read_text(encoding='utf8'))
    servers={k for k,v in (cfg.get('mcp_servers') or {}).items()
             if isinstance(v,dict) and v.get('enabled',True) and k not in TOOLSETS}
    return select_room_tools(requested,_get_platform_tools(cfg,'cli'),servers)


def launch(url,people,consent,voice,duplex,owner_pair,duration='30m',*,dry=False,local_search=False,room_tools=(),room_mode=''):
    from . import edi_live,process_manager as pm
    from .meet_bot import _parse_duration
    if (not edi_live.valid_room(url) or (people is not None and (type(people)!=int or not 2<=people<=8)) or consent is not True
        or not all(type(v)==bool for v in (voice,duplex,owner_pair,dry)) or (owner_pair and (not duplex or people!=2))
        or (duplex and (not voice or people not in (None,2))) or not isinstance(duration,str)
        or room_mode not in ('','full','web') or (room_mode and (not local_search or not duplex or people is not None or room_tools))
        or not re.fullmatch(r'(?:0m|[1-9][0-9]*[smh])',duration)
        or not (_parse_duration(duration) or 0)>0 and not room_mode
        or (not room_mode and (_parse_duration(duration) or 0)>7200)):
        return {'ok':False,'error':'invalid_room_consent_or_scope'}
    if dry:
        return {'ok':True,'dryRun':True,'people':people,'duplex':duplex,'ownerPair':owner_pair,'duration':duration,
                'roomTools':list(room_tools),'roomMode':room_mode}
    return pm.start(url=url,people=people,consent=True,voice=voice,duplex=duplex,owner_pair=owner_pair,
                    duration=duration,mode='room',session_id=None,guest_name=settings()['assistant'],local_search=local_search,
                    room_tools=room_tools,room_mode=room_mode)


def result_pages(answer):
    import textwrap
    pages=[]
    for block in re.split(r'\n\s*\n',answer):
        clean=' '.join(''.join(c if c.isprintable() else ' ' for c in block).split())
        pages.extend(textwrap.wrap(clean,width=360,break_on_hyphens=False))
    return pages


def private_console(run,*,shared=False):
    # This optional SSH prompt is not the meeting worker. EOF never stops a call.
    import time
    from .meeting_room import control
    if shared:
        print('Os pedidos digitados aqui também usam o modo da sala. Os resultados voltam à reunião.')
        print('Modo 1: peça uma pasta, um aplicativo ou o navegador do computador do Hermes. Para arquivo, use arquivo /caminho.')
        print('A duração conta a partir da admissão. Na sala ilimitada, a participação termina quando alguém encerra a reunião ou eu saio.')
        print('Para apresentar, peça “apresente o resultado”. Use “próxima página” ou “ocultar” para navegar.')
    else:
        print('Pedido enviado. Depois da admissão, você pode digitar uma tarefa aqui ou fechar a janela.')
        print('Digite o pedido direto aqui, mesmo sem Live. Exemplos: reconectar, mutar, desmutar, sair, pesquise energia solar.')
        print('Use “delegue: ...” para tarefas livres. Digite pedidos para conferir a fila e resultados para ler retornos privados.')
        print('Os pedidos dirigidos ao assistente já começam na sessão da sala. O controle privado tem histórico separado.')
        print('Após visualizar resultado N, use mostrar N P, chat N P ou falar N P para a página P. Use ocultar para encerrar a apresentação.')
    listed={}
    preview={}
    while True:
        try:
            line=input('Sala [Enter para fechar]: ' if shared else 'Controle privado [Enter para fechar]: ').strip()
            if not line:return
            if line.casefold()=='pedidos':
                rows=control('jobs','',run).get('untrusted_private_jobs',[])
                listed.clear()
                for number,row in enumerate(rows,1):
                    text=row['text']
                    safe=''.join(c if c.isprintable() else ' ' for c in text)
                    print(f"{number} [{row['status']}] {safe}")
                    if row['status']=='pending' and safe==text:listed[str(number)]=row['id']
                if not rows:print('Nenhum pedido registrado.')
                continue
            result_request=re.fullmatch(r'resultados?(?: (\d+))?',line,re.I)
            if result_request:
                rows=control('jobs','',run).get('untrusted_private_jobs',[])
                number=int(result_request[1]) if result_request[1] else None
                local=[(i,r['result']) for i,r in enumerate(rows,1) if (number is None or number==i)
                       and r.get('result',{}).get('kind') in ('cortex','draft','ask','hermes','web')]
                if not local:print('Ainda não há resultado disponível nesta sessão.')
                preview.clear()
                for i,result in local:
                    print(f"{i} [{result['kind']}]")
                    for page,body in enumerate(result_pages(result.get('answer','')),1):
                        preview[(str(i),str(page))]=body
                        print(f'Página {page}: {body}')
                    for text in (s.get('file') or s.get('url','') for s in result.get('sources',[])):
                        print(''.join(c if c.isprintable() else ' ' for c in str(text)))
                continue
            mine=re.fullmatch(r'meu (\d+)',line,re.I)
            submit=re.fullmatch(r'executar (\d+)',line,re.I)
            show=re.fullmatch(r'(mostrar|chat|falar) (\d+) (\d+)',line,re.I)
            if shared and line.casefold().startswith('arquivo '):
                result=control('document',line[8:].strip(),run)
                if result.get('error')=='invalid_document':
                    print('Confira o caminho absoluto no servidor e o formato do arquivo.')
                    continue
            elif show:
                body=preview.get((show[2],show[3]))
                if not body:
                    print('Confira o resultado e a página antes de apresentar.')
                    continue
                result=control({'mostrar':'show','chat':'chat','falar':'say'}[show[1].casefold()],body,run)
            elif line.casefold()=='ocultar':result=control('hide','',run)
            elif submit:
                ident=listed.pop(submit[1],None)
                if not ident:
                    print('Confira o texto exato em pedidos antes de executar.')
                    continue
                result=control('run-item',ident,run)
            elif mine:
                ident=listed.pop(mine[1],None)
                if not ident:
                    print('Confira o número e o texto em pedidos antes de confirmar a autoria.')
                    continue
                result=control('mine',ident,run)
            else:
                result=control('direct',line,run)
            if not result.get('queued'):
                print('Não enviei. Verifique se a sala já está ativa.')
                continue
            end=time.monotonic()+8
            while time.monotonic()<end:
                reply=control('receipts','',run)
                receipt=next((r for r in reply.get('receipts',[]) if r.get('id')==result['queued']),None)
                if receipt:
                    if receipt.get('ownerBound'):print('Origem vinculada nesta chamada.')
                    if receipt.get('extended'):print('Duração prorrogada em', receipt['extended'], 'minutos.')
                    elif receipt.get('submitted'):print('Pedido enviado ao executor. Aguarde o resultado.')
                    elif receipt.get('observed'):print('Mensagem observada no chat.')
                    elif receipt.get('contextSent'):print('Texto enviado ao Live; áudio no destino não confirmado.')
                    elif 'stage' in receipt:print('Apresentação ativa.' if receipt['stage'].get('active') else 'Apresentação encerrada.')
                    elif receipt.get('pending'):print('Pedido registrado para análise privada, sem execução automática.')
                    elif receipt.get('requested'):print('Comando recebido. Confira o efeito no Meet.')
                    else:print('Nenhuma tarefa nova. Confira o comando ou a fila.')
                    break
                time.sleep(.35)
            else:print('Sem recibo por enquanto. Verifique a fila antes de repetir.')
        except (EOFError,KeyboardInterrupt,OSError,StopIteration):return


def shortcut(dry=False):
    print('Google Meet 2.0 | Assistente independente')
    url=input('Cole o link limpo da reunião: ').strip()
    raw_duration=input('Duração após entrada em minutos [Enter, 0 ou sem limite]: ').strip().casefold()
    if raw_duration in ('','0','sem limite'):
        duration='0m'
    elif re.fullmatch(r'[1-9][0-9]*',raw_duration):
        duration=f'{raw_duration}m'
    else:
        return {'ok':False,'error':'invalid_size_or_duration'}
    print('Com o acordo de todos: áudio para a OpenAI, ata privada por legendas, chat, IA e busca externa.')
    print('Qualquer participante, inclusive quem entrar depois, pode pedir tarefas. Os resultados voltam à sala.')
    if live_pool_enabled():
        print('A voz pode reconectar usando outra conta OpenAI autorizada no perfil Hermes.')
    print('1 - Liberar todas as ferramentas e permissões')
    print('    Sessão normal do Hermes, com acesso aos dados e ações permitidos pelo perfil. Use só em sala de confiança.')
    print('2 - Liberar apenas pesquisas na web')
    mode={'1':'full','2':'web'}.get(input('O que autoriza nesta reunião? [1/2, outra resposta cancela]: ').strip())
    if not mode:return {'ok':False,'error':'cancelled'}
    result=launch(url,None,True,True,True,False,duration,dry=dry,local_search=True,room_mode=mode)
    if not dry and result.get('ok') and result.get('out_dir'):
        private_console(Path(result['out_dir']).name,shared=True)
    return result


def register(subs):
    subs.add_parser('shortcut',help='Interactive launch with explicit consent').add_argument('--dry-run',action='store_true')
    p=subs.add_parser('account',help='Set up or verify a separate Google profile')
    p.add_argument('operation',choices=['configure','login','verify','status','runtime','pool-on','pool-off'])
    p.add_argument('--email');p.add_argument('--owner');p.add_argument('--assistant',default=profile_name())
    p=subs.add_parser('quick',help='Standalone room launcher; no operator chat needed')
    p.add_argument('url',help='Plain Meet URL or - for stdin')
    p.add_argument('--people',type=int,help='Optional fixed roster (legacy)')
    p.add_argument('--duration',default='30m')
    for flag in ('consent','voice','duplex','owner-pair','dry-run'):
        p.add_argument('--'+flag,action='store_true')


def command(args):
    try:
        if args.meet_command=='shortcut':return shortcut(args.dry_run)
        if args.meet_command=='quick':
            url=sys.stdin.readline(128).strip() if args.url=='-' else args.url
            return launch(url,args.people,args.consent,args.voice or args.duplex,args.duplex,args.owner_pair,args.duration,dry=args.dry_run)
        if args.operation=='runtime':
            return {'ok':True,'python':sys.executable,'home':str(path().parent.parent)}
        if args.operation=='configure':
            save(args.email or input('E-mail da conta dedicada: ').strip(),args.owner or input('Seu nome completo no Meet: ').strip(),args.assistant)
        if args.operation=='login':return login()
        if args.operation=='verify':return verify()
        if args.operation in ('pool-on','pool-off'):
            set_live_pool(args.operation=='pool-on')
        return {'ok':True,'configured':bool(settings()['email']),'chrome':bool(chrome()),
                'loginChecked':False,'livePool':live_pool_enabled()}
    except (KeyboardInterrupt,EOFError):
        return {'ok':False,'error':'cancelled'}
    except Exception as exc:
        return {'ok':False,'error':str(exc) if isinstance(exc,ValueError) and re.fullmatch('[a-z_]+',str(exc)) else type(exc).__name__}
