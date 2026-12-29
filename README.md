# Google-Meet-Hermes 2.0

Um assistente de reuniões em português brasileiro para o [Hermes Agent](https://hermes-agent.nousresearch.com/docs). Ele entra no Google Meet com uma conta própria, acompanha as legendas e guarda uma ata privada. Se você quiser, também conversa, pesquisa e apresenta conteúdo aprovado. **Depois de iniciar a sala, você pode fechar o chat do Hermes.** O computador que executa o plugin precisa continuar ligado e conectado.

Este é um [fork independente sob licença MIT](NOTICE.md), não um produto oficial do Google, da OpenAI ou da Nous Research. Leia também [segurança, permissões e privacidade](SECURITY.md) antes de habilitar o plugin.

**Primeira vez?** Faça as etapas [1 a 3](#1-instalar). Para usar só a ata, não precisa configurar voz, Gmail, Agenda ou SSH.

| Quero… | O que usar |
|---|---|
| Entrar agora por link ou pelo chat | [Sala independente](#4-entrar-e-sair) |
| Conversar em dupla ou em grupo e recuperar a voz se ela parar | [Voz e pool do Hermes](#5-voz-e-troca-de-conta) |
| Abrir pelo Windows | [Atalho por SSH](#6-atalho-do-windows) |
| Convidar por horário, Gmail ou Google Agenda | [Agendamento e convites](#7-agendamento-e-convites) |
| Pedir pesquisas, mudar de modelo, consultar notas | [Pedidos durante a reunião](#8-pedidos-durante-a-reunião) |
| Falar, publicar no chat, apresentar slides e controlar tarefas | [Controles da sala](#9-controles-da-sala) |
| Consultar a ata ou resolver um problema | [Arquivos e diagnóstico](#10-arquivos-e-diagnóstico) |
| Entender riscos ou contribuir | [Segurança](SECURITY.md) · [Contribuição](CONTRIBUTING.md) |

## 1. Instalar

**Onde instalar:** Linux que executa o Hermes, usuário comum, Python 3.11+, Hermes Agent 1.0.8+ (o manifesto declara `>=1.0.8`; isso não garante compatibilidade futura), Git e [Google Chrome estável](https://www.google.com/chrome/) com sandbox funcional. O primeiro login precisa de desktop gráfico privado no mesmo host. O modo headless das chamadas seguintes não elimina essa exigência inicial. Para recursos que mostram janelas/pastas do host, é necessário um desktop X11 acessível ao processo (`DISPLAY=:...`, autorização X11, extensão XComposite, Thunar e `dbus-run-session` para pastas; instale também os pacotes Python indicados abaixo). A operação principal de sala/headless não exige X11, mas não oferece captura de janela/pasta sem esse host. macOS é experimental e não validado aqui para este guia; Windows é somente controle remoto via SSH para um host Linux, não uma instalação completa suportada. O plugin depende da interface web do Meet e de APIs internas do Hermes; mudanças nesses serviços podem exigir atualização.

**Antes:** se já existe outro plugin `google-meet`, confira `hermes meet status`, aguarde o fim da reunião e execute `hermes plugins disable google-meet`. Os dois registram o mesmo comando e as mesmas ferramentas. Não instale o original do catálogo por engano.

No terminal do servidor, use o perfil que participará das reuniões. Os exemplos usam o perfil padrão e Bash. Para outro perfil, confirme o `HERMES_HOME` efetivo antes de instalar.

```bash
hermes --version
hermes plugins list --user
H="${HERMES_HOME:-$HOME/.hermes}"
DIR="$H/plugins/google-meet-2"
mkdir -p "$H/plugins"
git clone https://github.com/RamonNiisan/Google-Meet-Hermes-2.0.git "$DIR"
```

O arquivo `plugin.yaml` deve ficar diretamente em `$DIR`. Se a pasta já existe, veja [atualização](#11-atualizar-ou-reverter) em vez de sobrescrevê-la. Revise o código e as dependências antes de carregar o plugin: ele roda com as permissões do seu usuário e não é um sandbox.

```bash
hermes plugins validate "$DIR" --json
hermes plugins enable google-meet-2
hermes meet account runtime
```

`runtime` mostra `home` (perfil) e `python` (executável usado pelo Hermes). Confira se `home` é o diretório escolhido. Para verificar as bibliotecas, substitua o caminho abaixo pelo **valor de `python`**, sem mudar para o Python global:

```bash
PY='/caminho/mostrado/em/python'
"$PY" -c 'import psutil, playwright, websockets; print("Dependências encontradas")'
```

Se faltarem pacotes, instale no ambiente do Hermes com [uv](https://docs.astral.sh/uv/) ou use `"$PY" -m pip install` no lugar de `uv pip install --python "$PY"` se ele tiver pip. Se a validação inicial impedir o carregamento, use o caminho do Python do ambiente virtual da instalação do Hermes e repita a validação depois. Em instalações gerenciadas, siga o procedimento do administrador; não use `sudo pip`.

```bash
uv pip install --python "$PY" 'psutil>=5.9' 'playwright==1.64.0' 'websockets==15.0.1'
# Opcionais: apresentação de PNG e acesso de leitura ao Gmail/Agenda
uv pip install --python "$PY" 'Pillow>=10'
uv pip install --python "$PY" 'google-auth>=2' 'google-auth-oauthlib>=1' 'google-api-python-client>=2'
hermes plugins validate "$DIR" --json
hermes meet --help
```

O complemento Python para apresentar janelas/pastas é opcional e separado das dependências principais. Instale-o no diretório de suporte do perfil com o Python do Hermes: `"$PY" -m pip install --target "$H/meet2/x11-lib" python-xlib==0.33 six==1.17.0`. Isso não instala dependências do sistema: é necessário um X11 autorizado com XComposite; para abrir pastas também são necessários Thunar e `dbus-run-session`.

Você deve ver `account`, `shortcut`, `quick`, `room` e `invites`. Abra uma conversa nova para o agente receber as ferramentas. Se usa um serviço de mensagens, recarregue-o em uma janela segura. Não é necessário iniciar uma conversa para usar o terminal.

## 2. Conectar a conta Google do assistente

Use **uma conta Google exclusiva**, diferente da sua. Ela é a participante que os outros verão. A configuração abaixo serve de exemplo: substitua o e-mail e o seu nome. `--owner` é o seu nome completo exatamente como aparece no Meet; `--assistant` é como você chama o assistente (padrão `EDI`). O comando não altera o nome público da conta Google.

```bash
hermes meet account configure --email bot@example.org --owner 'Alex Silva' --assistant EDI
hermes meet account status
hermes meet account login
```

1. Execute `login` no desktop gráfico do **mesmo usuário e servidor**. Em uma VPS, use um desktop remoto privado nesse servidor. A conexão SSH sozinha não mostra a janela.
2. Entre apenas na conta dedicada no Chrome que abrir. Conclua a autenticação no Google e feche essa janela. Não copie cookies do navegador pessoal nem coloque senha no terminal.
3. Execute `hermes meet account verify`. Procure `accountVerified: true` e `joined: false`. Isso abre e fecha o perfil **sem entrar em uma sala**. `account status` sozinho não comprova o login.

## 3. Testar antes de entrar

```bash
hermes meet shortcut --dry-run
```

Cole o exemplo fictício `https://meet.google.com/abc-defg-hij`, informe `30` minutos e digite `2`. O resultado deve incluir `dryRun: true` e `roomMode: web`. Repita com `1` para `full`. Não testa admissão ou voz.

Para simular a mesma entrada por comando, sem perguntas interativas:

```bash
hermes meet quick https://meet.google.com/abc-defg-hij --consent --duplex --dry-run
```

## 4. Entrar e sair

**Antes de uma chamada real:** combine com todos o armazenamento privado das legendas, a leitura de pedidos no chat da sala compartilhada, a ata e o uso de serviços externos para pedidos aprovados. Se houver voz, explique o processamento pela OpenAI e a eventual troca de conta. `--consent` declara o acordo já obtido, não o substitui. O aviso no chat não comprova que todos entenderam ou concordaram, nem identifica participantes com segurança. O modo de permissões completas deixa pedidos de qualquer participante, inclusive quem chegar depois, usar as permissões normais do perfil Hermes; use somente em salas de confiança. Veja [SECURITY.md](SECURITY.md) para limites e riscos.

- Use o link inteiro, sem `?`, parâmetros ou fragmento. Não precisa contar pessoas. O atalho aceita participação sem prazo; os modos legados usam os próprios prazos.
- Confira `hermes meet status`. Não inicie outra chamada se já houver uma ativa. Se o Meet pedir, admita o assistente em até 55 segundos.
- **Pelo chat:** “Entre em modo room no link [link] por 30 minutos. Todos concordam com a ata, a IA e a busca externa. Sem voz.” Para conversar, autorize também o envio de áudio à OpenAI. O agente usa `meet_join` com `mode=room`, sem `people`. O link sozinho não concede consentimento.
- **Pelo terminal ou atalho:** `hermes meet shortcut` pede link, minutos e uma escolha explícita para esta chamada. Garanta o acordo de todos, inclusive quem chegar depois. Se o acordo deixar de valer, use `hermes meet stop`.

```bash
LINK='https://meet.google.com/abc-defg-hij'
# Sem voz. Para conversar, use o primeiro exemplo da tabela.
hermes meet quick "$LINK" --duration 45m --consent
```

| Se quiser… | Comando alternativo, com o LINK real |
|---|---|
| Conversa em dupla ou grupo, com envio de áudio à OpenAI | `hermes meet quick "$LINK" --consent --duplex` |
| Fala de saída, sem enviar o áudio dos participantes ao Live | `hermes meet quick "$LINK" --consent --voice` |
| Dupla com o titular verificado e comandos limitados | `hermes meet quick "$LINK" --people 2 --consent --duplex --owner-pair` |
| Forma completa do comando de sala, só com fala de saída | `hermes meet room join "$LINK" --people 3 --consent --codex-live` |

`quick -` lê o link da entrada padrão. `room join` também aceita `--duration`, `--duplex` e `--owner-pair`. Sem `--people`, entradas e saídas não interrompem a conversa. Informar `--people` seleciona o modo antigo de composição fixa (2 a 8, incluindo o assistente), usado também nos agendamentos. Nesse modo, duplex exige 2. Use `--owner-pair` somente com `--people 2` e titular verificado por outro meio, nunca com microfone ou conta compartilhados.

```bash
hermes meet status
hermes meet transcript --last 10
# Quando quiser sair:
hermes meet stop
hermes meet status
```

Iniciar um processo não é entrar na reunião. Confira `alive`, `inCall`, `edi.accountVerified`, `captionsOn` e, se aplicável, `realtimeReady`. Ao sair, confira que `alive` e `inCall` não estão ativos. As ferramentas equivalentes são `meet_status`, `meet_transcript` e `meet_leave`. A quinta ferramenta, `meet_say`, atende o modo legado; em `room` use `room say`.

## 5. Voz e troca de conta

O login Google controla a presença. **ChatGPT Live** controla a voz. **O modelo de trabalho** responde às tarefas. Trocar uma dessas coisas não troca as outras.

1. Se ainda não houver login compatível, use `hermes auth add openai-codex` e conclua a autenticação oficial. É necessário ter acesso ao Live para a voz e aos modelos escolhidos para as tarefas. Não coloque credenciais no repositório.
2. A troca de conta de voz é **opcional e inicialmente desligada**. Use somente um perfil em que todas as contas elegíveis estejam autorizadas para esse conteúdo. Confira o [pool de credenciais do Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/credential-pools). Para ter alternativa é preciso outro login elegível, não duas cópias do mesmo login.
3. Antes da próxima reunião, execute `hermes meet account pool-on` e confira `livePool: true` em `hermes meet account status`. Para desativar, execute `hermes meet account pool-off`. A preferência vale para novas salas com a identidade configurada. Não altera a estratégia global do Hermes.

Se o Live informar um limite e o pool estiver habilitado, o plugin pede ao Hermes outra conta elegível do mesmo provedor. Erros de rede são tentados na mesma conta. Após erros 404 repetidos na conexão, o plugin pode consultar o seletor do Hermes de novo, sem marcar a conta como esgotada. A conta Google permanece na sala. A nova conexão não recebe uma cópia do áudio nem do histórico anterior. Pode ser necessário repetir o último pedido.

Sem Live, o atalho continua usando as legendas e o chat do Meet. Para ouvir também respostas curtas por voz sintetizada localmente, instale **opcionalmente** `espeak-ng` no servidor (`sudo apt install espeak-ng` no Debian/Ubuntu). Não há troca automática para uma API paga. No modo fixo `--owner-pair`, diga “Responda pelo chat” para permitir respostas públicas durante a queda e “Pare de responder pelo chat” para revogar. Veja [continuidade](CONTINUITY.md).

## 6. Atalho do Windows

O Windows é apenas o controle remoto. É preciso ter o **Cliente OpenSSH do Windows**, uma chave SSH já autorizada no Linux e a chave do servidor verificada. Em `%USERPROFILE%\.ssh\config`, use um alias confiável com `HostName`, `User` e, se necessário, `IdentityFile`. Exemplo de alias: `meu-hermes`. Confirme a impressão digital do servidor por outro canal no primeiro acesso. Não desative a verificação.

Copie [shortcut.cmd](shortcut.cmd) para uma pasta local. No PowerShell dessa pasta, substitua o alias e teste:

```powershell
$env:MEET_SSH_HOST = 'meu-hermes'
[Environment]::SetEnvironmentVariable('MEET_SSH_HOST', $env:MEET_SSH_HOST, 'User')
ssh.exe -T -o BatchMode=yes -o StrictHostKeyChecking=yes $env:MEET_SSH_HOST '~/.local/bin/hermes meet account status'
.\shortcut.cmd --test
```

O duplo clique usa SSH `-T`. Ajuste o caminho remoto se necessário. `--test` simula as mesmas perguntas sem entrar. Cole o link, informe os minutos (Enter para ficar sem prazo automático) e escolha `1` ou `2`. Qualquer outra resposta cancela, inclusive `sim`. O modo vale até o fim da reunião, mesmo quando alguém entra ou sai. Enter depois do envio fecha o controle sem tirar o assistente da chamada.

## 7. Agendamento e convites

**Escolha o caminho mais simples:** para marcar um horário, basta o agendamento local. Só conecte Gmail e Agenda se quiser que o plugin leia convites. Em ambos os casos, configure o relógio automático abaixo ou execute `hermes meet invites sync` no horário.

### Agendar sem acesso ao e-mail

```bash
hermes meet invites add --when 2027-01-15T14:00:00-03:00 \
  --url https://meet.google.com/abc-defg-hij --room abc-defg-hij \
  --people 3 --consent --dry-run
hermes meet invites list
```

Troque data, fuso, sala e total. `--room` deve coincidir com o código do link. A simulação **não** aparece na lista; retire `--dry-run` para salvar. Para falar, acrescente `--voice`; para dupla privada com acordo de áudio, `--duplex --pair-authorized`. Agendamento não habilita `--owner-pair`. Cancele com `hermes meet invites cancel ID`, usando o identificador da lista. A mesma sala no mesmo horário não é cadastrada duas vezes, mesmo após cancelar. Para reagendar, mude o horário.

### Conectar Google Agenda e Gmail (opcional)

1. Instale as dependências Google da etapa 1. No [Google Cloud](https://console.cloud.google.com/), crie ou escolha um projeto, ative **Gmail API** e **Google Calendar API** e configure a tela de consentimento OAuth. Se o app estiver em teste, inclua a conta dedicada como usuária de teste.
2. Crie um [cliente OAuth do tipo Aplicativo para computador](https://developers.google.com/workspace/guides/create-credentials#desktop-app). Salve o JSON diretamente em `$H/meet2/google-oauth-client.json`, com a pasta privada. Não envie esse arquivo por mensagem. Reutilize o `H` da etapa 1.
3. No desktop gráfico privado do servidor, execute os comandos abaixo. Escolha a **mesma conta dedicada**. O Google concederá leitura ampla de Gmail e eventos, não só do que passa pelo filtro. O plugin lê eventos e metadados de e-mails selecionados; não envia mensagens nem edita a agenda.

```bash
chmod 700 "$H/meet2"
chmod 600 "$H/meet2/google-oauth-client.json"
hermes meet invites connect
hermes meet invites trust titular@example.org
hermes meet invites scan --dry-run
```

Substitua `titular@example.org` pelo organizador autorizado, diferente do assistente. `connect` confirma o endereço e grava a autorização local. Para retirar confiança use `hermes meet invites untrust titular@example.org` e cancele reservas já aprovadas. Para revogar o acesso às APIs, desative a rotina e retire a permissão na conta Google.

- **Agenda:** crie um evento com data, hora e Meet na agenda principal. O criador e o organizador devem ser o mesmo remetente autorizado. Convide a conta do assistente e aceite o convite nessa conta. Com acordo de todos, coloque como descrição inteira `EDI-MEET-CONSENT:abc-defg-hij 3`, substituindo código e total. O prefixo é fixo, mesmo com outro nome de assistente. `sync` revalida o evento antes de entrar.
- **E-mail:** envie à conta do assistente o assunto `MEET2 https://meet.google.com/abc-defg-hij 2027-01-15T14:00:00-03:00 3` com os dados reais. Execute `hermes meet invites scan`, confira `hermes meet invites list` e verifique a origem por outro meio. Só então execute `hermes meet invites approve ID --consent`. O campo “De” não comprova identidade. Apagar o e-mail não cancela uma reserva aprovada.

`scan --dry-run` conta correspondências; `scan` importa sem entrar; `tick` processa horários locais e e-mails aprovados; `sync` também consulta e revalida o Google quando configurado. Convites externos iniciam **sem voz**. Cada reserva dura 30 minutos, expira com 5 minutos de atraso e não substitui uma chamada em andamento. `started` significa processo iniciado, não admissão. [Limites da busca e exemplos](INVITES.md).

### Executar no horário (Linux com systemd de usuário 250+)

O timer não é instalado automaticamente. Confira `ExecStart` em [google-meet-2.service](systemd/google-meet-2.service): o modelo usa o perfil padrão e `~/.local/bin/hermes`. Revise as reservas antes de ativar, pois `sync` pode iniciar uma chamada autorizada. Para personalizar o executável e o perfil/HERMES_HOME, use um drop-in; consulte [systemd/README.md](systemd/README.md). No mesmo terminal da etapa 1:

```bash
mkdir -p ~/.config/systemd/user
cp "$DIR"/systemd/google-meet-2.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now google-meet-2.timer
systemctl --user list-timers google-meet-2.timer
systemctl --user show google-meet-2.service -p Result -p ExecMainStatus
```

O serviço verifica novamente cerca de um minuto depois que o ciclo anterior termina. A sessão de serviços do usuário precisa permanecer disponível. Para suspender futuras entradas: `systemctl --user disable --now google-meet-2.timer`. Isso não encerra uma chamada já aberta.

## 8. Pedidos durante a reunião

**Sala única no atalho.** Converse normalmente, com ou sem outras pessoas. O Live recebe o áudio consentido e deve ignorar conversas paralelas. A quantidade de participantes não muda os turnos de conversa nem dá autoridade. As opções explícitas `--people` e `--owner-pair` da CLI antiga continuam separadas; não são usadas pelo atalho.

**Voz e chat.** Converse normalmente, sem precisar repetir o nome a cada frase. O Live seleciona as tarefas e continua disponível durante o trabalho. A voz confirma o pedido uma vez, em primeira pessoa, sem outro aviso do executor. O nome configurado e traços de estilo reconhecidos no `SOUL.md` do perfil orientam o Live; o arquivo completo não é enviado. O nome é uma pista forte, não uma palavra obrigatória. Conversas paralelas podem ser confundidas; “não era com você” descarta a resposta recente, sem desfazer ações já concluídas. O tempo conta da admissão. Para acrescentar minutos use `prorrogar 10` antes do encerramento. No chat ou sem Live, comece com o nome configurado (“Lia, compare estas fontes”) ou `delegue:`. Pedidos equivalentes entre legenda, chat e Live em até 12 segundos contam uma vez. A identificação do falante não decide se o pedido entra.

**Uma escolha por chamada:**

1. **Liberar todas as ferramentas e permissões** — sessão normal da CLI com as permissões nativas do perfil, sem a lista de grupos do plugin. Qualquer participante, inclusive quem chegar depois, pode pedir trabalho com dados e ações do perfil. Use só em salas de confiança. O provedor pode processar os dados consultados.
2. **Liberar apenas pesquisas na web** — busca pública com síntese sem ferramentas, sem iniciar o agente geral nem consultar arquivos ou MCPs. A fala e os quadros de texto continuam disponíveis.

O atalho não lê `room-tools.json`. Não é possível trocar o modo por fala ou chat. A escolha não desativa as proteções das ferramentas.

**Trabalho e retorno.** Os pedidos da sala e do controle do atalho têm retorno compartilhado, sem autorização por tarefa. O chat recebe o resultado em partes quando necessário e o Live recebe o conteúdo para falar, exceto em pedidos por texto ou de resposta no chat. Não confunda conclusão do executor com sucesso da ação: confira a resposta e os recibos de apresentação, chat e voz. `edi.roomJobs` não comprova recepção humana.

Peça “apresente o resultado” junto com a tarefa ou depois. “Próxima página” e “página anterior” navegam pelos quadros; `ocultar` no controle encerra a apresentação. `pedidos` e `resultado N` permitem conferir o histórico. O controle não precisa ficar aberto. Os modos antigos da CLI mantêm o fluxo próprio e não herdam o aceite.

| Exemplo | Efeito |
|---|---|
| “Pesquise na internet sobre energia solar.” | Pesquisa com resposta para a sala. |
| “Explique energia solar.” | Conversa com o Live. |
| “Mude o modelo para Astra.” / “Volte para o Luna.” | Troca o modelo **de trabalho** só nessa reunião e apenas para novas aprovações. |
| “Consulte no projeto Estudos sobre React e apresente.” | No modo 1, pede a consulta ao perfil e a apresentação do resultado. |
| “Procure no Cortex o HTML do painel de vendas.” | Pede uma busca à sessão. Não projeta o arquivo automaticamente. |
| “Apresente a página do YouTube.” | No modo 1, o plugin abre a aba isolada e verifica o envio do vídeo. |
| “Já terminou?” / “Saia da chamada.” | Consulta o estado do trabalho / encerra a participação do assistente. Saída e microfone não precisam de vínculo de identidade no atalho. |

No modo 1 o padrão vem do próprio perfil. Para mudar o modelo de trabalho nesta reunião, use `modelo NOME` ou os atalhos Luna/Astra. Não muda a voz nem o modelo global. Pedidos independentes podem trabalhar em paralelo com históricos separados. O [executor](WORKER.md) não amplia permissões. Os turnos não têm cronômetro de execução imposto pelo plugin. A duração escolhida limita a presença, não o trabalho. Ao sair, o compartilhamento termina; trabalhos autorizados podem concluir em privado na pasta da ocorrência, sem envio a outra sala.

**Notas locais opcionais:** o diretório padrão é `~/Cortex`. Para usar outro, defina `CORTEX_ROOT` no ambiente de lançamento. Se o diretório absoluto existir, a sessão inicia nele. No executor restrito `cortex` (não no agente completo), `Nome :: termos` procura Markdown em `Estado`, `Memória` e `Decisões` de projetos com `Mapa.md`, sem enviar trechos ao modelo. Em duplex, o áudio do pedido vai ao Live.

No **modo 1**, peça “pesquise a documentação e mostre a pesquisa no navegador”. A sessão usa `meet_present` para pesquisar ou abrir e trabalhar na aba apresentada (inclusive parâmetros e âncoras normais), ler, clicar, preencher, rolar e alternar abas. O Chrome de trabalho captura o vídeo e o áudio da aba e envia as faixas por WebRTC ao compartilhamento do Meet. A imagem mostra o conteúdo da aba, não o monitor ou outras janelas do operador. “Pare de apresentar” encerra a mídia, não a análise nem a chamada. Nenhum login pessoal é importado. Não inclua credenciais. A navegação pública usa um contexto isolado. A confirmação local de envio não prova recepção por outra pessoa.

Para trocar de página, peça a nova URL sem encerrar a apresentação. A mesma transmissão pode alternar entre aba e documento. Para enviar um link ao chat sem projetar a página, diga “mande este link no chat”. A sessão usa `meet_present` com `action=chat`, não `meet_say`. O recibo do chat observa uma nova mensagem na interface. “Saia da meeting” pede a saída individual, independentemente da fila de trabalho.

No modo 1, cole um link público no chat e diga “abra o link que enviei no chat”. O endereço não inicia uma tarefa sozinho. A referência vale por cinco minutos, depende de o painel de mensagens estar disponível e não inclui o histórico anterior à entrada. Se houver ambiguidade, indique o endereço exato.

As fontes abaixo são do computador que executa o Hermes, **não do cliente que abriu o atalho**. Não há seletor no computador do participante. No modo 1:

- Para apresentar um site com login, peça a página e indique a conta esperada. A sessão usa `meet_present action=browser` com `url` e `account`, sem senha. Requer `browser.use_real_profile` ativo e um perfil de trabalho já existente e livre do Chrome do Hermes, diretamente em `bot-desktop/`, diferente de `edi-google` e de `xdg`. Por padrão usa `Default`; para outro perfil defina `MEET_WORK_CHROME_PROFILE` no ambiente do processo Hermes como o nome da subpasta existente, por exemplo `Profile 1`. Confira o caminho em `chrome://version`: o último perfil usado não é selecionado automaticamente. Faça login em privado antes da reunião e feche o Chrome. A opção ligada não prova autenticação. Sem confirmação da identidade pela interface do site, não inicia a transmissão dessa aba. Nem todo site fornece um marcador compatível. `open` e `search` usam navegação pública isolada.
- Para mostrar uma pasta, peça “mostre a pasta de exemplos no explorador”. A sessão localiza o caminho autorizado e usa `folder` com `path` absoluto. No Linux, o plugin abre uma janela própria do Thunar no desktop do agente. Requer Bot Desktop ou X11 local com XComposite, Thunar, `dbus-run-session`, Pillow, psutil e python-xlib. Para instalar o complemento no perfil ativo: `python -m pip install --target "${HERMES_HOME:-$HOME/.hermes}/meet2/x11-lib" python-xlib==0.33 six==1.17.0`.
- Para outro aplicativo gráfico, a sessão identifica a janela com `computer_use` no dispositivo `agent` e usa `window` com `pid` e `window_id`. Transmite a imagem da janela, sem áudio do sistema ou recorte do monitor. O fechamento da janela encerra a fonte. O adaptador experimental de Windows para uma janela já aberta (inclusive Explorer) não implica suporte ao plugin completo no Windows. A abertura direta de pasta é do Linux.
- Para enviar um arquivo do servidor use `arquivo /caminho/absoluto` no controle privado. A seleção já pede apresentação. A sessão também pode apresentar arquivos autorizados pela ferramenta `meet_present`. Imagens PNG/JPEG/WebP/BMP/GIF/TIFF (quadro estático), arquivos de texto UTF-8 como TXT, Markdown e CSV, texto extraído de DOCX/PPTX/XLSX e PDF (PDF requer `pypdfium2` no ambiente do console ou em `meet2/pdf-lib` no perfil). A sessão pode localizar o arquivo solicitado e apresentar o caminho autorizado sem seleção manual no console. A transcrição não é executada como comando de leitura. Um documento aberto numa janela também pode ser mostrado pelo método anterior.

## 9. Controles da sala

No terminal privado, use `hermes meet status`. Copie **só o último componente de `outDir`** para `RUN`, não o link do Meet. Confira o destino: `chat`, `say`, `show` e `png` compartilham conteúdo com os presentes.

```bash
RUN='nome-da-pasta-desta-execucao'
hermes meet room jobs --session "$RUN"
hermes meet room receipts --session "$RUN"
hermes meet room watch --session "$RUN"
```

`jobs` mostra pedidos e resultados privados; `receipts` mostra os últimos recibos. `watch` acompanha mudanças sem executar nada. Interrompa o observador com Ctrl+C. Use o formato `hermes meet room AÇÃO VALOR --session "$RUN"`. Para texto pela entrada padrão, substitua o valor por `-`.

| Ação e valor | Para que serve |
|---|---|
| `chat 'A pauta foi aprovada.'` | Publica uma mensagem curta no chat geral. |
| `say 'Vamos ao próximo tópico.'` | Pede uma fala quando a voz está pronta. |
| `show 'Pauta: custos e prazos'` | Apresenta texto de até 700 caracteres em uma tela virtual, não o monitor. |
| `png /caminho/slide.png` | Apresenta um PNG local aprovado com Pillow, até 8 MB e 12 milhões de pixels. |
| `hide` | Interrompe a apresentação. Não recebe valor. |
| `direct 'Pesquise energia solar'` | Envia o pedido do operador da sala compartilhada direto ao executor, sem segunda confirmação. |
| `bind-owner -` | Alternativa para vincular a participação do titular por identificador conferido independentemente, via entrada padrão. |
| `request 'Resumir o tema'` | Registra um pedido pendente, sem executá-lo. |
| `approve 'Escreva uma pauta curta' --job ID --kind draft` | Executa o texto aprovado. Use o ID de `jobs` e o tipo `draft`, `web` ou `cortex`. |
| `arm 'energia solar' --kind web --phrase 'pesquise energia solar'` | Autoriza uma única consulta fixa para aquela frase do titular. |
| `scope 'site:support.google.com/meet' --kind web --phrase 'ativar legendas'` | Autoriza uma consulta com base e palavras limitadas. Também aceita `cortex` com o nome do projeto como base. |
| `claim 'Escopo aprovado' --job ID` | Um operador assume um pedido externo pendente. Não executa um agente sozinho. |
| `finish 'Resultado conferido' --job ID` ou `fail 'Motivo' --job ID` | O operador registra o desfecho privado do pedido assumido. |

`arm` e `scope` mantêm a sessão restrita mesmo após consumir a regra. Em `approve`, `arm` e `scope`, use `--share-web` **apenas** para autorizar a divulgação de uma síntese da busca pública e do primeiro link. Não é uma permissão para divulgar notas ou rascunhos. `queued` indica fila, não entrega. Confira o recibo e, para áudio e imagem, confirme a recepção com alguém na chamada.

## 10. Arquivos e diagnóstico

No `home` indicado por `account runtime`, `meet2/` guarda configurações e autorizações, `bot-desktop/edi-google/` guarda a sessão do Chrome e `workspace/meetings/RUN/` contém `transcript.txt`, `minutes.md`, `jobs.json`, `status.json` e recibos. A ata é baseada nas legendas PT-BR, que podem errar ou omitir palavras. O modo sala não grava áudio localmente. Não há expurgo automático: restrinja o acesso, revise a retenção e não publique esses arquivos. A sessão de trabalho também usa o histórico normal do perfil Hermes, separado da ata.

| Sintoma | Próxima verificação |
|---|---|
| `PTY allocation request failed on channel 0` | Atualize o atalho. Use `ssh.exe -T` com T maiúsculo, sem `-t` ou `-tt`. Teste também o modo normal, cancelando na confirmação. |
| `account` não existe | Confira perfil e `hermes plugins list --user`. Desative a versão antiga e abra uma nova sessão. |
| Login falha ou perfil ocupado | Feche somente a janela dedicada, confira a conta e rode `hermes meet account verify`. Nunca copie o perfil pessoal. |
| Apareceu na sala, mas continua mudo | Em `hermes meet status`, veja `edi.admission.blockedBy` (por exemplo, `lobby`), `captionsOn` e `edi.continuity` (`online`, `lastFailure`, `retries`). Se o Live caiu, chame o assistente pelo nome e confira o chat. Só o modo de composição fixa exige conferir a lista e o total de participantes. |
| Entrou, mas não concluiu a preparação | Confira acesso ao chat e às legendas. Perda das legendas ou da sala pode encerrar a chamada. |
| A voz parou | Veja `edi.continuity` em `status`: `failure`, `retry_waiting`, `retries`, `poolRotations` e `online`. Uma seleção não prova reconexão. Confira a assinatura e a disponibilidade do Live. |
| Não há resposta a um pedido | Confira `room jobs`, `room receipts`, o vínculo de identidade e a busca do Hermes. Não repita a ordem se o trabalho já começou. |
| Convite não iniciou | Confira fuso, `invites list`, aprovação, marcador da Agenda, validade do OAuth e timer. Não execute `sync` como teste se houver reservas prontas para iniciar. |

### Compatibilidade com o plugin original

Estes caminhos têm outra configuração e **não são necessários para `room`**. `hermes meet setup` verifica dependências; `hermes meet install` prepara o Chromium e `hermes meet auth` abre o login legado. Nos ajustes do plugin, `guest_name` define o nome do convidado e `caption_language` recebe o nome exato do idioma exibido no Meet em inglês. Deixe em branco para os padrões. A sala `room` usa a conta dedicada e legendas em português do Brasil. Para `hermes meet join LINK --mode transcribe`, use essa sessão ou a admissão como convidado quando permitida (`--guest-name`, `--headed`, `--duration`). `edi` usa o Chrome dedicado para legendas; `codex-live` é conversa privada sem a ata de `room`. `realtime` requer acesso pago à API OpenAI configurado no ambiente seguro do Hermes e dispositivos virtuais de áudio; `hermes meet install --realtime` oferece instalar os componentes do sistema. `hermes meet say 'Texto'` é o comando de fala legado. Não existe passagem automática da assinatura para esse modo pago.

Para nós remotos legados, prepare o navegador na máquina executora e use `hermes meet node run --host 127.0.0.1 --port 18789` com um túnel privado. O processo exibe um segredo local: não compartilhe a tela nem salve a saída. No controlador, `hermes meet node approve --help` mostra os argumentos de pareamento (nome, URL do túnel e token). Essa interface usa argumento de processo: evite máquinas compartilhadas e históricos de terminal. Confira `hermes meet node list`, `hermes meet node ping NOME` ou `status NOME` e selecione `--node NOME` no `join` compatível. `hermes meet node remove NOME` desfaz o registro. Não exponha a porta publicamente. O modo `room` é local ao servidor, não usa esses nós.

## 11. Atualizar ou reverter

Sem reunião em andamento, suspenda o timer se instalado. Faça backup do código **fora de `plugins/`** e anote a revisão atual. Se instalou por clone, revise as mudanças e use `git -C "$DIR" pull --ff-only`. Para ZIP, troque a pasta inteira pela versão revisada, sem mesclar arquivos antigos. Repita a validação, `account verify` e `shortcut --dry-run`, atualize o atalho do Windows e só então reative o timer se necessário. Não substitua o perfil Google nem as configurações privadas.

Para voltar ao original: `hermes plugins disable google-meet-2`, restaure a instalação anterior se necessário e execute `hermes plugins enable google-meet` somente se ela existir. Abra nova sessão. Não deixe o agendador do fork apontando para o plugin antigo.

**Para contribuir:** veja a [arquitetura](references/ARCHITECTURE.md) e a [licença](LICENSE). No ambiente de desenvolvimento com Hermes, pytest, pytest-asyncio, Pillow, Playwright, Chromium e Node, rode os testes a partir da pasta **pai**, não de dentro do plugin:

```bash
cd "$(dirname "$DIR")"
"$PY" -m pytest -q google-meet-2/tests
hermes plugins validate "$DIR" --json
```

Os testes não entram em uma reunião real. Para validar áudio, autorização de terceiros ou apresentação de ponta a ponta, use uma sala de teste com participantes informados.
