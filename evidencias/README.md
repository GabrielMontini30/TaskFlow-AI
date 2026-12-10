# Evidências e Roteiro de Validação Manual (Integração Real)

Esta pasta documenta o roteiro de validação ponta a ponta do **TaskFlow AI** no **ADK Web** com **Gemini** e **Trello**, e serve como destino opcional para capturas de tela sanitizadas.

> **Segurança:** antes de salvar ou publicar qualquer captura nesta pasta, garanta que **nenhuma credencial** (`.env`, API keys, tokens, secrets ou URLs com parâmetros de autenticação) apareça nas imagens.

## Status dos testes manuais

Os testes manuais de integração real entre **Gemini**, **Google ADK (`adk web`)** e **Trello** foram executados com sucesso, validando:

- [x] Início da sessão com consulta de data atual (`get_current_date`) no fuso `America/Sao_Paulo`
- [x] Criação de múltiplas tarefas na lista **A fazer** com retorno dos IDs reais
- [x] Correção de datas e fuso horário (prazo relativo como `"amanhã"` exibido no dia local correto no Trello)
- [x] Listagem geral de tarefas (ID, nome, descrição, prazo local e status)
- [x] Filtragem por status (incluindo sinônimos como `pendente` e variações sem acento)
- [x] Movimentação de tarefas entre **A fazer**, **Em andamento** e **Concluído**
- [x] Tratamento de tarefas inexistentes sem falso sucesso
- [x] Arquivamento mediante confirmação explícita vinculada ao cartão selecionado (sem exclusão permanente)

## Roteiro reproduzível

1. Configure o arquivo `.env` na raiz (com base em [`.env.exemplo`](../.env.exemplo)) e confira as listas **A fazer**, **Em andamento** e **Concluído** no quadro configurado em `TRELLO_BOARD_NAME`.
2. Inicie o ADK Web a partir da raiz do projeto com o ambiente virtual ativo:

```cmd
.venv\Scripts\activate.bat
adk web
```

3. Acesse `http://localhost:8000`, selecione **`taskflow_agent`** e execute os cenários:

| Etapa | Ação / Mensagem sugerida no ADK Web | Comportamento validado |
| --- | --- | --- |
| **1. Data atual** | Enviar `"Olá"` | Consulta `get_current_date`, informa a data em `America/Sao_Paulo` e pergunta as tarefas do dia. |
| **2. Criação de tarefas** | Cadastrar três tarefas (incluindo uma com prazo `"hoje"`, uma sem prazo e uma com prazo `"amanhã"`) | Cria os cartões em **A fazer** e retorna os IDs reais. |
| **3. Prazo no Trello** | Conferir no Trello o cartão criado para `"amanhã"` | Data exibida corresponde ao dia seguinte no fuso local (horário padrão `12:00` local / `15:00Z`). |
| **4. Listagem geral** | `"Liste todas as minhas tarefas"` | Exibe ID, nome, descrição, prazo local e status de todos os cartões abertos. |
| **5. Movimentação** | Mover uma tarefa para **Em andamento** e depois para **Concluído** | Atualiza a lista do cartão no Trello e confirma origem → destino. |
| **6. Filtragem** | `"Quais tarefas estão pendentes?"` | Filtra apenas os cartões da lista **A fazer**. |
| **7. Sem acento e inexistente** | Testar `"comecado"`, `"concluido"` e uma tarefa inexistente | `"comecado"` move para **Em andamento**, `"concluido"` lista **Concluído** e tarefa inexistente retorna erro claro. |
| **8. Arquivamento seguro** | `"Quero arquivar a tarefa ..."` e confirmar explicitamente | Exige confirmação vinculada ao ID do cartão antes de arquivar (`closed=True`), nunca excluindo permanentemente. |
