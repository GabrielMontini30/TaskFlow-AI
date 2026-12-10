# TaskFlow AI

Agente conversacional em Python para gestão de tarefas no **Trello** por linguagem natural, construído com **Google ADK**, **Gemini API** e **py-trello** para o desafio da **DIO**.

---

## Visão geral e destaques

- **5 ferramentas ADK tipadas** (`get_current_date`, `create_task`, `list_tasks`, `update_task_status` e `archive_task`) com contratos de retorno estruturados.
- **5 melhorias estruturais** implementadas sobre o projeto-base `agent04` (fuso horário consciente, normalização robusta de status, serviço Trello centralizado com validação de ambiguidade, arquivamento seguro com confirmação vinculada ao ID e sanitização de erros/credenciais).
- **45 testes automatizados (`pytest`)** 100% aprovados com mocks, sem consumir cotas das APIs do Gemini ou do Trello.
- **Testes manuais de integração real aprovados** no **ADK Web** com **Gemini** e **Trello**, validando criação, listagem, filtragem, movimentação, correção de datas, tarefas inexistentes e arquivamento mediante confirmação.

---

## Tecnologias utilizadas

| Camada | Tecnologia | Versão validada | Papel no projeto |
| --- | --- | --- | --- |
| Linguagem | Python | 3.14.7 (compatível com 3.10+) | Base da aplicação e tipagem das ferramentas |
| Framework de Agentes | Google ADK (`google-adk`) | 2.16.0 | Orquestração do `root_agent`, Tool Calling e interface `adk web` |
| Modelo LLM | Gemini API (`google-genai`) | 3.9.0 | Modelo padrão `gemini-3.5-flash-lite` (configurável via `GEMINI_MODEL`) |
| Integração Trello | `py-trello` | 0.20.1 | Cliente Python para a Trello REST API v1 (boards, lists e cards) |
| Configuração | `python-dotenv` | 1.2.4 | Carregamento explícito do `.env` na raiz do projeto |
| Fuso horário | `zoneinfo` + `tzdata` | 2026.6 | Datas timezone-aware em `America/Sao_Paulo` e conversão segura para UTC |
| Testes automatizados | `pytest` | 9.2.0 | Suíte de 45 testes unitários isolados com mocks |

---

## Funcionalidades implementadas

| Ferramenta ADK | Responsabilidade |
| --- | --- |
| `get_current_date` | Consulta data, hora e dia da semana atuais no fuso configurado em `APP_TIMEZONE` (padrão `America/Sao_Paulo`). Acionada na primeira mensagem da sessão para informar a data atual e perguntar as tarefas do dia. |
| `create_task` | Cria cartões na lista **A fazer** com nome, descrição opcional e prazo opcional (`hoje`, `amanhã`, `depois de amanhã`, `YYYY-MM-DD`, `DD/MM/YYYY` ou ISO-8601), retornando o ID real criado e permitindo várias tarefas na mesma conversa. |
| `list_tasks` | Lista todas as tarefas abertas do quadro ou filtra por status, retornando ID, nome, descrição, prazo local e status, informando explicitamente quando a lista está vazia. |
| `update_task_status` | Localiza cartões por ID ou nome e move entre **A fazer**, **Em andamento** e **Concluído**. Em caso de nomes duplicados/ambíguos, não altera nenhum cartão e retorna todas as opções com seus IDs para esclarecimento. |
| `archive_task` | Arquiva (`closed=True`) um cartão no Trello sem jamais excluí-lo permanentemente. Exige confirmação explícita do usuário vinculada ao `card.id` exato antes de efetivar o arquivamento. |

---

## Arquitetura do projeto

```text
taskflow-ai/
├── taskflow_agent/
│   ├── __init__.py          # Exporta `agent` e `root_agent` de forma compatível com ADK Web
│   ├── agent.py             # Carrega .env da raiz e configura o root_agent (Google ADK + Gemini)
│   ├── tools.py             # 5 ferramentas tipadas com docstrings e retornos estruturados
│   └── trello_service.py    # Autenticação Trello, descoberta segura de quadro/listas, fuso e sanitização
├── tests/
│   ├── __init__.py
│   └── test_tools.py        # 45 testes automatizados com mocks (sem consumir Gemini nem Trello)
├── evidencias/
│   └── README.md            # Roteiro de validação manual e diretrizes para capturas sem segredos
├── .env.exemplo             # Modelo das variáveis de ambiente (apenas placeholders)
├── .gitignore               # Bloqueia .env, .venv, caches, sessões .adk e bancos locais
├── requirements.txt         # Dependências Python compatíveis
└── README.md
```

```mermaid
flowchart LR
    U["Usuário (ADK Web)"] --> A["root_agent (Google ADK)"]
    A <--> G["Gemini API (gemini-3.5-flash-lite)"]
    A --> T["Tool Calling (taskflow_agent/tools.py)"]
    T --> S["TrelloService (taskflow_agent/trello_service.py)"]
    S <--> TR["Trello REST API v1 (py-trello)"]
```

---

## Tool Calling e integração com APIs

### Como funciona o Tool Calling

No Google ADK, as cinco funções Python de [`taskflow_agent/tools.py`](taskflow_agent/tools.py) são registradas em `root_agent.tools` ([`taskflow_agent/agent.py`](taskflow_agent/agent.py)). O ADK gera automaticamente as declarações de ferramentas (nome, parâmetros, tipos e docstrings) enviadas ao modelo Gemini:

1. O usuário envia uma instrução em linguagem natural no ADK Web (ex.: *"Crie a tarefa Revisar slides para amanhã"*).
2. O Gemini decide qual ferramenta invocar (por exemplo, `get_current_date` e `create_task`) e preenche os parâmetros estruturados.
3. O Google ADK executa a função Python localmente, validando entradas, normalizando status/datas e chamando [`taskflow_agent/trello_service.py`](taskflow_agent/trello_service.py).
4. A função devolve um dicionário estruturado (`success`, `message`, dados do cartão ou `error_code`).
5. O modelo responde ao usuário estritamente com base no retorno real da ferramenta — nunca afirmando sucesso quando `success` é `False`.

### Integração com a Gemini API (Google ADK)

- O módulo [`taskflow_agent/agent.py`](taskflow_agent/agent.py) chama `load_project_env()` explicitamente antes de instanciar `root_agent`, garantindo que o `.env` da raiz seja carregado independentemente do diretório de execução.
- A autenticação utiliza `GOOGLE_API_KEY` com `GOOGLE_GENAI_USE_VERTEXAI=FALSE`.
- O modelo é configurado por `GEMINI_MODEL`, adotando **`gemini-3.5-flash-lite`** como padrão quando a variável estiver vazia ou ausente.

### Integração com a Trello REST API (`py-trello`)

- Toda a comunicação com o Trello passa pela classe `TrelloService` em [`taskflow_agent/trello_service.py`](taskflow_agent/trello_service.py), instanciando `TrelloClient` com `TRELLO_API_KEY`, `TRELLO_API_SECRET` e `TRELLO_TOKEN`.
- As consultas operam exclusivamente sobre quadros, listas e cartões **abertos** (`open`), evitando colisões com itens arquivados.
- Os prazos são enviados no formato ISO-8601 em UTC (`YYYY-MM-DDTHH:MM:SS.000Z`) após validação no fuso horário configurado em `APP_TIMEZONE` e convertidos de volta para exibição local nas listagens.

---

## Cinco melhorias implementadas em relação ao `agent04`

1. **Datas e prazos com fuso horário consciente (`zoneinfo` + `tzdata`)**: vencimentos informados sem hora recebem o horário local documentado **`12:00`** em `APP_TIMEZONE`, são convertidos para UTC (`15:00Z` em `America/Sao_Paulo`) e verificados novamente no fuso local, eliminando o deslocamento de dia ao salvar no Trello.
2. **Normalização robusta de status e acentos**: remove diacríticos, espaços extras e diferenças de caixa, aceitando sinônimos (`pendente`/`a fazer`; `fazendo`/`iniciado`/`começado`/`em andamento`; `concluído`/`concluido`/`finalizado`/`feito`/`terminado`) e garantindo que **`começado`** e **`iniciado`** mapeiem sempre para **Em andamento**, nunca para **A fazer**.
3. **Serviço centralizado com proteção contra ambiguidade (`TrelloService`)**: elimina a repetição de conexões por função, recusa seleção silenciosa de quadros ou listas duplicados, permite mapear nomes customizados de listas via `TRELLO_LIST_TODO`, `TRELLO_LIST_DOING` e `TRELLO_LIST_DONE`, e solicita desambiguação por ID quando existem cartões com nomes repetidos.
4. **Arquivamento seguro com confirmação vinculada ao ID**: implementa `archive_task` usando `card.set_closed(True)` (nunca exclusão permanente) e exige confirmação explícita do usuário vinculada ao `card.id` exato antes de efetivar a ação.
5. **Tratamento estruturado de erros e sanitização de segredos**: todas as ferramentas capturam exceções, nunca relatam falso sucesso em falhas da API e sanitizam automaticamente chaves, secrets e tokens de qualquer mensagem de erro (`sanitize_error_message`), acompanhadas de `requirements.txt` corrigido (`python-dotenv`, `tzdata`, `pytest`) e 45 testes automatizados.

---

## Instalação no Windows (CMD)

Pré-requisito: **Python 3.10+** (validado com **Python 3.14.7**).

Abra o **Prompt de Comando (CMD)** na raiz do projeto e execute:

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

---

## Configuração das variáveis de ambiente

### 1. Credenciais do Gemini

1. Acesse o [Google AI Studio](https://aistudio.google.com/) e gere sua chave de API (`GOOGLE_API_KEY`).
2. Configure `GOOGLE_GENAI_USE_VERTEXAI=FALSE` e, opcionalmente, `GEMINI_MODEL=gemini-3.5-flash-lite` (modelo padrão adotado quando vazio).
   - *Observação:* disponibilidade, cotas e eventual cobrança dependem do plano ativo da sua conta Google AI — não presuma acesso gratuito ilimitado ou garantido.

### 2. Credenciais e quadro do Trello

Seguindo o guia oficial do `agent04`:

1. Acesse [https://trello.com/power-ups/admin/](https://trello.com/power-ups/admin/) e crie um Power-Up no seu workspace.
2. Na aba **API Key**, copie `TRELLO_API_KEY` e `TRELLO_API_SECRET`.
3. Gere o token acessando no navegador (substituindo `SUA_API_KEY`):
   ```text
   https://trello.com/1/authorize?expiration=never&name=TaskFlowAI&scope=read,write&response_type=token&key=SUA_API_KEY
   ```
4. Autorize o acesso e copie o token em `TRELLO_TOKEN`.
5. No Trello, crie ou confira o quadro definido em `TRELLO_BOARD_NAME` (padrão `DIO`) com as listas abertas **A fazer**, **Em andamento** e **Concluído** (ou defina `TRELLO_LIST_TODO`, `TRELLO_LIST_DOING` e `TRELLO_LIST_DONE`).

### 3. Arquivo `.env`

Copie [`.env.exemplo`](.env.exemplo) para `.env` na raiz do projeto e preencha com suas credenciais locais (`.env` está bloqueado no [`.gitignore`](.gitignore) e nunca deve ser versionado):

```env
# Gemini / Google ADK
GOOGLE_GENAI_USE_VERTEXAI=FALSE
GOOGLE_API_KEY=SUA_GOOGLE_API_KEY_AQUI
GEMINI_MODEL=gemini-3.5-flash-lite

# Trello API
TRELLO_API_KEY=SUA_TRELLO_API_KEY_AQUI
TRELLO_API_SECRET=SEU_TRELLO_API_SECRET_AQUI
TRELLO_TOKEN=SEU_TRELLO_TOKEN_AQUI
TRELLO_BOARD_NAME=DIO

# Fuso horário (IANA)
APP_TIMEZONE=America/Sao_Paulo

# Opcional: mapeamento customizado de nomes de listas no Trello
# TRELLO_LIST_TODO=A fazer
# TRELLO_LIST_DOING=Em andamento
# TRELLO_LIST_DONE=Concluído
```

---

## Execução com ADK Web

Com o ambiente virtual ativo na raiz do projeto:

```cmd
.venv\Scripts\activate.bat
adk web
```

1. Abra `http://localhost:8000` no navegador.
2. Selecione **`taskflow_agent`**.
3. Envie uma mensagem inicial (ex.: `"Olá"`).
   - *Nota:* a interface do `adk web` aguarda a primeira mensagem do usuário para iniciar o turno; ao recebê-la, o agente consulta `get_current_date`, informa a data local e pergunta suas tarefas do dia.

---

## Testes executados e resultados reais

### 1. Testes automatizados (45 testes unitários com mocks)

Executados na `.venv` sem consumir cotas das APIs externas:

```cmd
.venv\Scripts\python.exe -m pytest -v
```

**Resultado real:** **45 testes aprovados (`45 passed`)**, cobrindo:
- Normalização de status, acentos, espaços e garantia de que `começado`/`iniciado` nunca se confundem com `A fazer`;
- Datas relativas (`hoje`, `amanhã`, `depois de amanhã`), fuso horário `America/Sao_Paulo`, conversão para UTC e verificação da data local (inclusive em horários noturnos);
- Criação de tarefas (com e sem prazo, múltiplas tarefas, nome/data inválidos);
- Listagem geral, filtros por status, lista vazia e status inválido;
- Movimentação por nome ou ID, tarefa inexistente e desambiguação para nomes duplicados sem alteração prévia;
- Arquivamento seguro exigindo confirmação explícita vinculada ao ID do cartão (nunca exclusão permanente);
- Falhas da API do Trello sem falso sucesso e sanitização de chaves/tokens em mensagens de erro;
- Validação de quadro/lista ausentes ou ambíguos e mapeamento customizado de listas;
- Registro das 5 ferramentas no `root_agent` e descoberta pelo ADK Web (`GET /list-apps` → `HTTP 200`, `['taskflow_agent']`).

### 2. Testes manuais de integração real (Gemini + Google ADK + Trello)

Todos os cenários de integração real no **ADK Web** conectados às APIs reais do **Gemini** e do **Trello** foram **executados e validados com sucesso**, confirmando:

- **Criação de tarefas:** criação de cartões na lista **A fazer** com retorno real dos IDs e suporte a múltiplas tarefas na conversa.
- **Listagem e filtragem:** exibição completa de tarefas (ID, nome, descrição, prazo local e status) e filtragem por status/sinônimos (como pendentes e variações sem acento).
- **Movimentação entre listas:** transição correta de cartões entre **A fazer**, **Em andamento** e **Concluído**.
- **Correção de datas e fuso horário:** criação de tarefa com prazo relativo (como `"amanhã"`) refletida na data local correta no quadro do Trello, sem recuo de dia.
- **Tratamento de tarefas inexistentes:** resposta clara informando que o cartão não foi encontrado, sem inventar sucesso nem alterar outros cartões.
- **Arquivamento mediante confirmação:** solicitação prévia de confirmação explícita vinculada ao cartão selecionado e efetivação apenas do arquivamento (`closed=True`), preservando o histórico no Trello.

O roteiro completo de validação manual e as orientações para anexar capturas sem exposição de credenciais estão documentados em [`evidencias/README.md`](evidencias/README.md).

---

## Limitações conhecidas

- O `adk web` aguarda uma primeira mensagem do usuário para iniciar o primeiro turno do agente.
- O funcionamento ponta a ponta depende de conectividade de rede, credenciais válidas no `.env` e cotas ativas na Gemini API e na Trello API.
- Não utiliza banco de dados próprio nem frontend separado — o Trello é a única fonte de verdade das tarefas e o ADK Web é a interface de conversação.
- Por segurança, o arquivamento apenas fecha o cartão no Trello (`closed=True`) e não realiza exclusão permanente.

---

## Créditos e referências

- **Projeto-base da DIO:** inspirado na análise exclusiva da pasta [`agents/agent04`](https://github.com/digitalinnovationone/agent-carbon-footprint/tree/main/agents/agent04) do repositório [`digitalinnovationone/agent-carbon-footprint`](https://github.com/digitalinnovationone/agent-carbon-footprint) e seu guia de configuração da API do Trello.
- **Google Agent Development Kit (ADK):** [https://google.github.io/adk-docs/](https://google.github.io/adk-docs/)
- **py-trello:** [https://github.com/sarumont/py-trello](https://github.com/sarumont/py-trello)
