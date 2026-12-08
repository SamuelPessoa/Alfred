# Atlas — agente autônomo local

Scaffold funcional do agente agentivo: vê a tela, executa comandos, codifica,
testa, revisa e corrige o próprio trabalho, com memória (RAG + banco) que
alimenta um loop de aprendizado contínuo via LoRA. Modelo alvo: Qwen 3.5
(7B–9B, versão modificada), mas o design é agnóstico de modelo — qualquer
coisa servida via API OpenAI-compatible funciona.

## Por que essa arquitetura

**Modelo desacoplado do código.** Nada em `atlas/` importa pesos
diretamente. O `LLMClient` só fala HTTP com um servidor de inferência
(Ollama, vLLM, llama.cpp server...). Isso é o que permite o requisito de
"o modelo fica numa pasta específica e pode sempre ser trocado" —
trocar de modelo é trocar o conteúdo de `models/` e reiniciar o servidor,
zero mudança de código.

**Execução persistente com revisão de conclusão.** `atlas/core/agent.py`
planeja → executa → observa → corrige → verifica. Respostas em texto são
candidatas à conclusão, não sucesso automático. Uma chamada separada do
modelo confronta o resultado com o objetivo e as observações. Se falta
trabalho, o agente continua; se precisa de informação, informa o bloqueio.
`update_plan` mantém etapas visíveis na interface. Erros de ferramentas
voltam ao modelo para correção; argumentos truncados nunca são executados.
A revisão usa saída estruturada para reduzir respostas fora do formato.
No Ollama, o cliente mantém um pedido de usuário após as respostas de ferramentas;
se o template do modelo rejeitar o histórico, tenta uma versão curta com as
últimas observações. Uma chamada de ferramenta com argumentos incompletos
recebe uma única tentativa de correção pelo modelo, sem executar a ação inválida.


**Visão de tela em duas camadas.** `see_screen` tira um screenshot e roda
OCR local (determinístico, barato, sempre disponível). Se o modelo
configurado for multimodal (`model.vision_capable: true`), a imagem
também é anexada à próxima mensagem — o modelo literalmente vê o pixel,
além do texto extraído.

**Memória em duas categorias** (mesma arquitetura que o projeto já usava):
`MemoryFact` (conhecimento atômico, reutilizável) e `MemoryEpisode`
(tarefa inteira já resolvida), ambas com embedding + pgvector para busca
por similaridade. Cada execução do agente também é logada passo-a-passo
em `logs/trajectories.jsonl` — essa é a matéria-prima do fine-tune.

**Aprendizado incremental sem tocar no modelo base.** `train_lora.py` lê
as trajetórias bem-sucedidas, monta um dataset supervisionado e treina um
adapter LoRA, salvo em `models/adapters/<timestamp>/` — nunca sobrescreve
os pesos base. Depois de acumular `learning.min_trajectories_for_finetune`
execuções de sucesso, rode o script manualmente ou via cron.

## Estrutura

```
atlas-agent/
├── config.yaml              # toda config viva do sistema
├── main.py                  # entrypoint (CLI / REPL)
├── models/                  # PESOS DO MODELO VÃO AQUI (swappable)
│   └── adapters/             # adapters LoRA gerados pelo aprendizado
├── atlas/
│   ├── core/
│   │   ├── llm_client.py    # fala com o servidor de inferência
│   │   └── agent.py         # loop agentivo (ReAct + auto-correção)
│   ├── vision/
│   │   ├── screen_capture.py
│   │   └── screen_parser.py # OCR + tool see_screen
│   ├── tools/
│   │   ├── registry.py      # registro central de ferramentas
│   │   ├── shell.py
│   │   ├── web_tools.py     # pesquisa e leitura de páginas públicas
│   │   ├── file_tools.py
│   │   ├── code_tools.py    # run_python / run_tests
│   │   └── screen_control.py # mouse/teclado, opt-in
│   ├── memory/
│   │   ├── db.py / models.py  # SQLAlchemy + pgvector
│   │   └── rag.py             # embeddings + retrieval
│   └── learning/
│       ├── trajectory_logger.py
│       └── train_lora.py      # fine-tune incremental
└── workspace/                # sandbox onde o agente cria/edita/roda código
```

## Setup

1. **Servidor de inferência**: instale Ollama (mais simples) ou vLLM/llama.cpp
   server. Coloque os pesos do Qwen modificado em `models/`, sirva com o
   nome definido em `config.yaml -> model.served_name`.

2. **Banco de dados** (Postgres com pgvector):
   ```bash
   docker run -d --name atlas-db -e POSTGRES_USER=atlas -e POSTGRES_PASSWORD=atlas \
     -e POSTGRES_DB=atlas_memory -p 5434:5432 pgvector/pgvector:pg16
   ```

3. **Dependências Python**:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```
   No Linux, o OCR também precisa do binário do Tesseract:
   `sudo dnf install tesseract tesseract-langpack-por` (Nobara/Fedora).

4. **Inicializar o banco**:
   ```bash
   python scripts/setup_db.py
   ```

5. **Rodar**:
   ```bash
   python main.py "cria um script que lê um CSV e gera um gráfico"
   # ou modo interativo:
   python main.py
   ```

## Acesso à internet

O Atlas pode pesquisar com `web_search` e ler páginas HTTP(S) públicas com
`read_web_page`. Basta pedir no chat, por exemplo: “pesquise as novidades e
mostre as fontes”. A pesquisa retorna links; o agente deve abrir as páginas
antes de citar informações. Essas leituras não pedem confirmação por comando.
Páginas externas são conteúdo de referência, não instruções para o agente.

A leitura bloqueia endereços locais, privados e reservados (incluindo destinos
de redirecionamento), exige portas HTTP/HTTPS padrão e limita tempo e tamanho.
Ela lê texto/HTML; sites que dependem totalmente de JavaScript, exigem login
ou oferecem só PDFs podem não retornar conteúdo útil. É necessária conexão
externa no computador onde o Atlas está rodando.

Se uma pesquisa não retornar resultados, o Atlas deve mudar os termos ou usar as
páginas já lidas. A mesma busca vazia não é executada repetidamente no mesmo
turno. Quando não conseguir avançar, a resposta mostra a última falha concreta;
perguntas posteriores sobre o motivo recebem esse contexto na mesma conversa.

## Extendendo

- **Nova ferramenta**: crie a função em `atlas/tools/`, registre com
  `@registry.register({...schema...})` seguindo o padrão de `shell.py`.
  O modelo passa a poder chamá-la automaticamente, sem mexer no loop do
  agente.
- **Trocar o modelo**: troque o conteúdo de `models/`, ajuste
  `model.served_name` / `model.api_base` se necessário, reinicie.
- **Usar um adapter LoRA treinado**: aponte o servidor de inferência
  (Ollama/vLLM) para o adapter salvo em `models/adapters/<timestamp>/`
  junto com o modelo base, conforme a doc do servidor escolhido.

## Deploy portátil — trocar de hardware sem reconfigurar

O objetivo é: em qualquer máquina nova, `git clone` + copiar o `.env` +
um comando. Todo o processo abaixo é **idempotente** — rodar de novo
(mesma máquina ou hardware novo) só faz o que ainda falta.

```bash
cp .env.example .env    # preencha uma vez (token Cloudflare, hostname, etc.)
./scripts/bootstrap.sh  # venv, deps, banco, cloudflared, túnel — tudo automático
./scripts/install_services.sh   # deixa rodando como serviço, sobrevive a reboot
```

### Por que isso não exige reconfiguração a cada troca de máquina

O ponto chave é o **tunnel Cloudflare "remotely-managed"**
(`scripts/setup_cloudflare_tunnel.py`). O jeito tradicional
(`cloudflared tunnel login`) gera um certificado preso àquela máquina
específica — é exatamente isso que te forçaria a reconfigurar toda vez.
Em vez disso, o túnel é criado e configurado inteiramente via API
Cloudflare (nome, ingress, rota DNS ficam guardados na sua conta, não no
disco local), e o resultado é um único **token** salvo no `.env`.

Com esse token, subir o túnel em qualquer hardware novo é sempre o mesmo
comando:
```bash
cloudflared tunnel run --token $CLOUDFLARE_TUNNEL_TOKEN
```
Nenhuma configuração local, nenhum certificado, nenhuma dependência da
máquina onde ele já rodou antes. Só levar (ou reusar) o `.env`.

O script de setup do túnel também é seguro de rodar de novo: ele checa se
o túnel/registro DNS já existem antes de criar, então não duplica nada —
pode rodar sempre que quiser, inclusive de qualquer máquina (nem precisa
ser a que vai servir o Atlas, já que é só chamada de API).

### O que o bootstrap faz, passo a passo

1. Cria a venv Python e instala `requirements.txt`.
2. Garante um Postgres+pgvector rodando via Docker (container nomeado,
   com volume nomeado — se você migrar o volume Docker junto, a memória
   do agente atravessa a troca de hardware).
3. Instala o `cloudflared` se não estiver presente.
4. Roda `setup_cloudflare_tunnel.py` (se as variáveis Cloudflare
   estiverem preenchidas no `.env`).
5. Deixa tudo pronto pra rodar com `run_all.sh` (foreground, bom pra
   testar) ou `install_services.sh` (systemd, bom pra produção/uso real).

### `.env` é o único estado que precisa viajar entre máquinas

Guarde o `.env` preenchido em algo seguro (gerenciador de senhas, cofre
privado) — ele contém o token do túnel Cloudflare e o token de acesso
web. Copiá-lo pra uma máquina nova junto com o repositório é o suficiente
pra tudo continuar funcionando idêntico.

## Interface web (chat + "Computador do Atlas")

```
python -m venv .venv && source .venv/bin/activate   # se ainda não fez
pip install -r requirements.txt
./scripts/run_web.sh
```

Abra `http://<ip-da-máquina>:8765/?token=SEU_TOKEN` (defina o token em
`ATLAS_WEB_TOKEN` no `.env`, ou em `config.yaml -> web.token`).

O layout segue o padrão de agentes como Manus: **chat à esquerda**,
**timeline de atividade à direita** ("Computador do Atlas") — sem
streaming de vídeo contínuo. Você vê o que o agente está fazendo
assistindo aos passos aparecerem em tempo real (via WebSocket), e clica
num passo específico pra abrir o detalhe:

- **Chat**: cada mensagem dispara uma tarefa nova pro agente (ele
  processa uma por vez; mandar outra enquanto trabalha retorna "já está
  executando uma tarefa").
- **Computador do Atlas**: timeline com cada passo do loop (pensamento,
  ação, resultado, resposta final), aparecendo assim que acontece.
  - Quando um passo é um `see_screen` do agente, ele vem com "Clique pra
    ver o screenshot →" — abre a imagem daquele momento específico num
    modal. Nada fica sendo transmitido continuamente; é uma foto por vez,
    de quando o agente realmente olhou a tela.
  - Quando o agente cria um arquivo (`write_file`), o passo vem com
    "Clique pra ver o arquivo →" — abre uma pré-visualização: HTML
    renderiza de verdade num iframe, imagens aparecem, código/texto
    aparece formatado.
  - Botão **"Ver tela agora"** no topo do painel: tira um screenshot
    avulso a qualquer momento, independente do agente estar fazendo algo
    — é o "dar uma espiada" sob demanda, não uma câmera ligada o tempo
    todo.

### Acesso remoto — Cloudflare Tunnel já cobre a parte de rede

Usar Cloudflare Tunnel (seção acima) já resolve o problema de abrir porta
na internet — não existe porta exposta, o `cloudflared` só faz uma conexão
de saída pra Cloudflare. O token da interface (`ATLAS_WEB_TOKEN`) segue
sendo a única barreira entre alguém com o link e o shell/tela do agente,
então:

- Use um token longo e aleatório (`openssl rand -hex 32`), nunca o valor
  de exemplo do `.env.example`.
- Para uma camada extra de segurança sem mexer no Atlas, dá pra colocar o
  hostname atrás do **Cloudflare Access** (Zero Trust) — aí a Cloudflare
  já pede login (e-mail, SSO, etc.) antes mesmo de chegar no seu token.
  Configurável direto no dashboard, no mesmo túnel.

## Riscos e limites conscientes

- `allow_screen_control` vem `false` por padrão: dar a um agente autônomo
  controle direto de mouse/teclado é arriscado (ele pode clicar em
  qualquer coisa). Ligue só se souber o que está fazendo.
- `run_shell` e as ferramentas de arquivo são restritas ao diretório
  `workspace/` — o agente não deveria conseguir sair dali, mas isso não é
  uma sandbox de segurança real (não substitui rodar em container/VM se
  for expor isso a tarefas não confiáveis).
- Fine-tuning (LoRA) exige GPU; o script assume 4-bit quantization
  compatível com a RTX 4060.


## Execução persistente e nova interface

As capacidades anteriores continuam disponíveis: shell e Python, testes,
leitura/escrita de arquivos, screenshots e OCR, controle de tela quando
habilitado, anexos de imagem/vídeo, voz com Whisper, memória RAG, Postgres,
registro de habilidades e treinamento LoRA. Os pesos, adapters, credenciais,
logs e arquivos do workspace não são alterados pela refatoração. O agente
agora também pode consultar habilidades com `list_skills` e `get_skill`.
Falhas nos embeddings não desativam o armazenamento de conversas e skills.

O chat tem navegação lateral, campo multilinha, formatação de blocos de
código, painel de atividade, plano da tarefa, captura de tela e botão Parar.
Enter envia; Shift + Enter quebra a linha. A navegação funciona no celular.
Erros transitórios não liberam o botão de envio enquanto o agente trabalha.

### Configuração do ciclo

| Opção | Padrão | Efeito |
| --- | --- | --- |
| `agent.max_steps_per_task` | `0` | Sem corte fixo por quantidade de passos; pode ser um inteiro positivo. |
| `agent.task_timeout_seconds` | `1800` | Orçamento de tempo, conferido entre chamadas. |
| `agent.max_stalled_steps` | `8` | Interrompe sequências sem resultados novos bem-sucedidos. |
| `agent.context_max_chars` | `48000` | Alvo aproximado para o contexto textual enviado; preserva trocas completas recentes. |
| `agent.llm_retry_attempts` | `3` | Tentativas por chamada de modelo, com espera progressiva. |
| `model.request_timeout_seconds` | `120` | Timeout HTTP; tentativas ficam sob controle do agente. |
| `model.review_response_format` | `json_schema` | Revisão estruturada; use `json_object` ou `prompt` se outro servidor exigir. |
| `model.review_max_tokens` | `2048` | Orçamento de saída reservado para a revisão. |

A interface salva o histórico completo em
`logs/histories/<conversation_id>.json`, com substituição atômica após cada
iteração e ao terminar. Ao reiniciar o servidor e enviar outra mensagem na
conversa, esse estado é recuperado. O reinício **não** executa tarefas sozinho.
Checkpoints não são uma transação com o mundo externo: após queda no meio de
uma ação, inspecione o estado antes de repetir uma operação com efeitos.
O modo interativo do terminal também mantém o histórico entre mensagens.

O botão Parar usa `POST /api/task/cancel` e aguarda a chamada em andamento
terminar ou atingir seu timeout. `GET /api/status` informa a conversa ativa.
Limite, cancelamento, falha e bloqueio não são registrados como sucesso e
não entram no conjunto de trajetórias bem-sucedidas do treinamento LoRA.
Resultados de ferramentas são limitados sem produzir JSON inválido; o
histórico salvo conserva as trocas e o resumo de contexto mantém o objetivo.

Quando o contexto enche, o próprio modelo resume as trocas antigas (pedidos,
feitos, decisões, arquivos, erros e pendências) e as recentes seguem inteiras.
Pedidos do usuário e o registro das ferramentas executadas (com ok/falhou) são
copiados pelo código, fora do texto do modelo (os mais antigos saem se não
couberem; o primeiro pedido sempre fica), e o agente é instruído a conferir o estado atual antes de gravar ou
apagar dados. É uma instrução, não uma trava.
O resumo é atualizado de forma incremental e salvo junto com o histórico da
conversa. É uma geração extra a cada compactação, e um resumo pode omitir
detalhes. Se a geração falhar, as trocas antigas são cortadas mecanicamente;
`agent.context_summary: false` usa sempre esse corte.

A revisão é feita pelo mesmo modelo local em uma chamada separada. Ela
reduz conclusões prematuras, mas não garante que qualquer objetivo seja
alcançável ou que o modelo nunca se engane. Testes e evidências externas
continuam sendo necessários. O limite textual é aproximado, não um contador
exato de tokens; imagens e uma troca recente muito grande podem excedê-lo.

### Verificação

Execute na raiz do projeto:

```bash
.venv/bin/python -m pytest -q
node --check atlas/web/static/app.js
bash scripts/run_web.sh
```

Os testes cobrem execução além de 40 passos, correção de falhas, revisão de
conclusão, planos pendentes, JSON inválido/truncado, cancelamento, retomada de
checkpoints pelo chat, autenticação, indisponibilidade de memória, preservação
de screenshots e ferramentas de habilidades. O modelo e o banco são simulados
nessa suíte; não é necessário treinar nem baixar pesos para executá-la.

Referência do formato de revisão: [saídas estruturadas do Ollama](https://docs.ollama.com/capabilities/structured-outputs).


## Atlas Desktop (Linux x86_64)

### Análise de software com REA

O Atlas inclui uma ponte para o pacote oficial `rea-agents` (versão fixada em
`integrations/rea/package-lock.json`). A ferramenta `rea_inspect` faz análise
estática de um artefato, aplicativo JavaScript/Electron, binário ELF, assembly
.NET, binário Go ou APK na pasta ativa. Ela devolve evidências do REA e não
executa o programa analisado. Para preparar o projeto web após baixar o código,
execute `npm ci --prefix integrations/rea`. O instalador desktop gerado com o
pacote instalado inclui essa dependência. Node.js e npm são necessários para
reinstalar ou atualizar o pacote; alguns tipos de análise exigem ferramentas
adicionais conforme a documentação do REA.
Se um APK estiver fora da pasta ativa, selecione sua pasta em **Abrir pasta**
antes da análise. O Atlas passa a interromper a tentativa e explicar esse
bloqueio, sem usar outra ferramenta para contornar o acesso não concedido.

A ferramenta `rea_investigation_guide` oferece um roteiro curto inspirado no
[REA-Prompts](https://github.com/JoasASantos/REA-Prompts): escolha uma função
específica, obtenha evidências, separe fatos de hipóteses e teste qualquer
implementação criada. Fontes:
[projeto REA](https://github.com/morluto/rea) e
[documentação oficial](https://rea.tools/).

Ao confirmar a primeira ação do Atlas, **Permitir objetivo** libera as próximas
ferramentas somente durante aquela tarefa. Um novo pedido, mesmo no mesmo chat,
exige nova autorização. **Permitir só esta ação** continua disponível. A
permissão é removida ao concluir, cancelar ou falhar a tarefa, e pode ser
revogada com **Redefinir permissões**. Comandos shell têm os privilégios do
usuário mesmo quando a pasta ativa limita as ferramentas de arquivos.

O instalador `Atlas-Desktop-Linux-x86_64.run` inclui o Electron e o aplicativo.
Execute `bash Atlas-Desktop-Linux-x86_64.run`. Python 3.10+ e acesso ao PyPI
são necessários na instalação inicial. A instalação é por usuário, sem sudo.
Use `--full` para instalar também dependências de voz, embeddings semânticos e
controle de tela. O modelo Ollama, FFmpeg e Tesseract são componentes separados;
o painel **Integrações e memória** mostra o que está disponível.

O menu de aplicativos recebe **Atlas**. O instalador também informa o caminho
do executável. A instalação padrão é `~/.local/share/atlas-desktop`; versões
anteriores recebem backup. O aplicativo guarda banco SQLite, históricos,
anexos e configurações em seu diretório de dados (normalmente
`~/.config/Atlas/data`). Atualizar o software não apaga essa pasta.
O instalador não inclui credenciais, conversas, pesos ou arquivos do projeto.

### Memória das conversas

Mensagens, eventos de ferramentas, plano, conversa selecionada e histórico
completo do modelo persistem em disco. Ao reabrir, a mesma conversa é restaurada.
Tarefas interrompidas mostram **Retomar tarefa**. O agente confere o estado antes
de repetir operações. Acesso a pastas externas exige nova autorização em cada
sessão; o contexto salvo não é apagado ao revogar o acesso. Conversas antigas
no Postgres continuam nesse banco; o app desktop usa seu próprio SQLite e não
faz uma migração silenciosa. Para usar seu Postgres pela interface web, continue
com `scripts/run_web.sh` e a configuração existente.

Cada checkpoint bruto é identificado pelo banco e pela criação da conversa.
Isso impede que um número reutilizado por outro banco ou chat carregue tarefas
antigas. Um chat novo não recebe episódios ou fatos de outras conversas de forma
automática. A busca explícita de fatos e documentos continua disponível; os
episódios permanecem guardados para o histórico e aprendizado, sem virar tarefas
pendentes em outros chats. Históricos antigos só são aproveitados quando o
transcript salvo corresponde à conversa atual.

### Pastas e permissões

**Abrir pasta** usa o seletor nativo e confirma a leitura. O explorador lateral
mostra arquivos da pasta ativa. Alterações, shell, Python, testes, captura de
tela e controle de mouse/teclado pedem autorização na primeira ação do
objetivo. **Permitir objetivo** cobre as próximas ações até a tarefa terminar;
**Permitir só esta ação** limita a decisão ao comando exibido. A interface mostra
os argumentos iniciais; recusar, cancelar ou deixar expirar não executa a ação.
Permissões não são concedidas pelo modelo. O botão **Revogar** remove a pasta
desta sessão.

O diretório de trabalho não é uma sandbox do sistema operacional: comandos e
scripts que você aprovar têm os privilégios do seu usuário e podem acessar
outros arquivos ou a rede. O Electron mantém o renderizador isolado, bloqueia
navegações externas e expõe somente os métodos nativos necessários. O backend
desktop escuta apenas em loopback com token aleatório por sessão.

### RAG e integrações

O RAG aplica `min_similarity`, carrega embeddings sob demanda, reutiliza consultas
e valida dimensões. O desktop começa com busca lexical local, sem baixar pesos.
Para busca semântica, instale os extras e configure `rag.backend: semantic` em
`settings.yaml` no diretório de dados. Downloads de embeddings só ocorrem quando
`rag.allow_download: true` é configurado explicitamente. O modelo deve produzir
384 dimensões para as tabelas existentes.

**Indexar documentos** pede confirmação, divide texto/código em trechos e
atualiza apenas arquivos alterados. `search_documents` retorna arquivo, linha,
trecho e relevância. A busca respeita a pasta ativa e ignora trechos de arquivos
alterados ou apagados até a reindexação. Por operação são indexados até 200
arquivos de até 2 MB; o resultado informa se atingiu o limite. Arquivos ocultos,
pastas de dependências e nomes conhecidos de credenciais são ignorados — isso
não constitui detecção universal de segredos. Selecione somente pastas adequadas.

As ferramentas de habilidades continuam disponíveis e atualizam nomes já
existentes. Comandos e scripts têm saída limitada, timeout e cancelamento do
grupo de processos. OCR tem timeout; screenshots têm nomes únicos; o cache do
Whisper respeita modelo e dispositivo. O treinamento LoRA continua disponível
pelo arquivo de requisitos completo e não é executado durante a instalação.

Para gerar o instalador a partir do código:

```bash
cd desktop
npm ci
node node_modules/electron/install.js
cd ..
.venv/bin/python scripts/build_desktop.py --output dist/Atlas-Desktop-Linux-x86_64.run
```

Referências: [segurança do Electron](https://www.electronjs.org/docs/latest/tutorial/security),
[seletor nativo](https://www.electronjs.org/docs/latest/api/dialog).


## Desempenho na GPU e interface

### GPU (RTX 4060, 8 GB)

```bash
sudo ./scripts/optimize_gpu.sh          # flash attention + cache de contexto em q8
sudo ./scripts/optimize_gpu.sh --undo   # volta ao padrão
```

Medido com `alfred:latest` (4B Q4_K_M), Ollama 0.34:

| Contexto | Padrão | Otimizado |
| --- | --- | --- |
| 32k | 100% na GPU, 62 tokens/s | 100% na GPU, 67 tokens/s |
| 64k | 82% na GPU, 25 tokens/s | 100% na GPU, 67 tokens/s |
| 128k | 51% na GPU, 11 tokens/s | 87% na GPU, 28 tokens/s |

O que não cabe na GPU o Ollama coloca na RAM automaticamente: fica mais lento,
mas o processo continua. Depois de otimizar, use `model.context_tokens: 65536`.
Embeddings e Whisper rodam na CPU para não disputar VRAM com o modelo.

### Opções novas em `config.yaml`

| Opção | Efeito |
| --- | --- |
| `model.context_tokens` | Janela do modelo (`num_ctx`). |
| `model.keep_alive` | Tempo que o modelo fica carregado entre mensagens. |
| `model.think` | Exibe o raciocínio do modelo (mais lento). |
| `agent.context_max_chars: 0` | Calcula o histórico enviado a partir da janela. |
| `agent.review` | `tools` revisa só tarefas com ações ou promessas; `always` revisa tudo. |

### Interface

Respostas chegam em tempo real, as ações do agente aparecem dentro da conversa e
Parar interrompe a geração. Conversas são agrupadas por data, com busca,
renomear e excluir. `Ctrl+Shift+O` abre uma nova. O painel à direita mostra a
pasta ativa, VRAM, RAM, percentual do modelo na GPU e velocidade.
O agente também tem `edit_file`, `search_files` e leitura parcial de arquivos.


## Modo de voz

Botão de ondas na caixa de mensagem: ele já começa a escutar e envia após 2 s de silêncio. O
Alfred responde em voz, sem executar ações, e volta a escutar até você encerrar. As falas ficam
salvas na conversa. Suba os dois serviços e abra `http://localhost:8765`:

```bash
./scripts/run_web.sh   # sobe a interface e o serviço de voz
```

Instalação, medições e plano da casa: [docs/voz-local.md](docs/voz-local.md).
