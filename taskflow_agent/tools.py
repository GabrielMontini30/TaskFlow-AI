"""Ferramentas ADK do TaskFlow AI para gestão de tarefas no Trello.

Todas as funções retornam dicionários estruturados com o campo booleano `success`,
tratam exceções com sanitização de mensagens e nunca afirmam sucesso quando a API falha.
"""

from __future__ import annotations

from typing import Any

from .trello_service import (
    CANONICAL_STATUS_LABELS,
    DEFAULT_DUE_HOUR,
    DEFAULT_DUE_MINUTE,
    WEEKDAYS_PT,
    TrelloService,
    TrelloServiceError,
    get_current_datetime,
    get_timezone_name,
    normalize_status,
    parse_due_date,
    sanitize_error_message,
)


def get_trello_service() -> TrelloService:
    """Instancia o serviço centralizado do Trello (ponto único para injeção em testes)."""
    return TrelloService()


def get_current_date() -> dict[str, Any]:
    """Retorna a data e hora atual no fuso horário configurado (padrão: America/Sao_Paulo).

    Deve ser chamada na primeira mensagem da sessão para informar a data de hoje ao
    usuário e perguntar as tarefas do dia, bem como sempre que for necessário interpretar
    prazos relativos como "hoje" e "amanhã".

    Returns:
        Dicionário estruturado com data ISO, data formatada (DD/MM/YYYY), hora local,
        dia da semana em português e fuso horário ativo.
    """
    try:
        now = get_current_datetime()
        tz_name = get_timezone_name()
        weekday = WEEKDAYS_PT[now.weekday()]
        return {
            "success": True,
            "date_iso": now.strftime("%Y-%m-%d"),
            "date_br": now.strftime("%d/%m/%Y"),
            "time_local": now.strftime("%H:%M:%S"),
            "datetime_iso": now.isoformat(),
            "weekday": weekday,
            "timezone": tz_name,
            "message": (
                f"Hoje é {weekday}, {now.strftime('%d/%m/%Y')}, "
                f"{now.strftime('%H:%M')} ({tz_name})."
            ),
        }
    except Exception as exc:
        return {
            "success": False,
            "error_code": "timezone_error",
            "message": sanitize_error_message(exc),
        }


def create_task(
    name: str,
    description: str = "",
    due_date: str = "",
) -> dict[str, Any]:
    """Cria uma nova tarefa (cartão) na lista 'A fazer' do quadro configurado no Trello.

    Args:
        name: Nome/título obrigatório da tarefa.
        description: Descrição opcional com detalhes da tarefa.
        due_date: Prazo opcional. Aceita "hoje", "amanhã", "depois de amanhã",
            "YYYY-MM-DD", "DD/MM/YYYY", com ou sem horário (ex.: "amanhã 15:00" ou
            "11/12/2026"). Quando informado sem horário, aplica o horário padrão local
            (12:00 no fuso configurado) antes de converter para UTC.

    Returns:
        Dicionário estruturado contendo o ID real do cartão criado, status inicial,
        prazo local/UTC e indicador real de sucesso.
    """
    clean_name = (name or "").strip()
    clean_desc = (description or "").strip()
    raw_due = (due_date or "").strip()

    if not clean_name:
        return {
            "success": False,
            "error_code": "invalid_input",
            "message": "O nome da tarefa é obrigatório para criar um cartão no Trello.",
        }

    try:
        parsed_due = parse_due_date(raw_due) if raw_due else None
    except ValueError as exc:
        return {
            "success": False,
            "error_code": "invalid_due_date",
            "message": sanitize_error_message(exc),
        }

    try:
        service = get_trello_service()
        created = service.create_card(
            name=clean_name,
            description=clean_desc,
            due_utc_iso=parsed_due["due_utc_iso"] if parsed_due else None,
        )
        if not created.get("id"):
            return {
                "success": False,
                "error_code": "trello_api_error",
                "message": "A API do Trello não retornou um ID válido para o cartão criado.",
            }

        task_payload: dict[str, Any] = {
            "id": created["id"],
            "nome": created["nome"],
            "descricao": created["descricao"],
            "status": created["status"],
            "prazo_local": created["prazo_local"],
            "prazo_data_local": created["prazo_data_local"],
            "prazo_utc": created["prazo_utc"],
            "fuso_horario": parsed_due["timezone"] if parsed_due else get_timezone_name(),
            "horario_padrao_aplicado": bool(parsed_due["used_default_time"]) if parsed_due else False,
        }

        due_note = ""
        if parsed_due:
            due_note = f" com prazo para {task_payload['prazo_local']} ({task_payload['fuso_horario']})"
            if parsed_due["used_default_time"]:
                due_note += (
                    f" [horário padrão {DEFAULT_DUE_HOUR:02d}:{DEFAULT_DUE_MINUTE:02d} aplicado]"
                )

        return {
            "success": True,
            "message": (
                f"Tarefa '{task_payload['nome']}' criada com sucesso na lista "
                f"'{task_payload['status']}' (ID: {task_payload['id']}){due_note}."
            ),
            "task": task_payload,
        }
    except TrelloServiceError as exc:
        return {
            "success": False,
            "error_code": "trello_service_error",
            "message": sanitize_error_message(exc),
        }
    except Exception as exc:
        return {
            "success": False,
            "error_code": "trello_api_error",
            "message": f"Não foi possível criar a tarefa no Trello: {sanitize_error_message(exc)}",
        }


def list_tasks(status: str = "todas") -> dict[str, Any]:
    """Lista todas as tarefas abertas do quadro ou filtra por status.

    Args:
        status: Filtro de status. Aceita "todas" (padrão) ou variações/sinônimos de
            "A fazer" (ex.: "pendente"), "Em andamento" (ex.: "fazendo", "iniciado",
            "começado") e "Concluído" (ex.: "concluido", "finalizado", "feito", "terminado").

    Returns:
        Dicionário estruturado contendo total, filtro aplicado, lista de tarefas
        (nome, descrição, prazo, status e ID) e mensagem clara quando a lista está vazia.
    """
    raw_status = "todas" if status is None else status
    try:
        canonical = normalize_status(raw_status, allow_all=True)
    except ValueError as exc:
        return {
            "success": False,
            "error_code": "invalid_status",
            "message": sanitize_error_message(exc),
        }

    filter_label = "Todas" if canonical == "todas" else CANONICAL_STATUS_LABELS[canonical]

    try:
        service = get_trello_service()
        tasks = service.list_cards(canonical_status=canonical)
        total = len(tasks)
        if total == 0:
            if canonical == "todas":
                empty_msg = "Nenhuma tarefa aberta foi encontrada no quadro."
            else:
                empty_msg = f"Nenhuma tarefa aberta foi encontrada com o status '{filter_label}'."
            return {
                "success": True,
                "filtro_aplicado": filter_label,
                "total": 0,
                "tarefas": [],
                "message": empty_msg,
            }

        return {
            "success": True,
            "filtro_aplicado": filter_label,
            "total": total,
            "tarefas": tasks,
            "message": f"Encontrada(s) {total} tarefa(s) para o filtro '{filter_label}'.",
        }
    except TrelloServiceError as exc:
        return {
            "success": False,
            "error_code": "trello_service_error",
            "message": sanitize_error_message(exc),
        }
    except Exception as exc:
        return {
            "success": False,
            "error_code": "trello_api_error",
            "message": f"Não foi possível listar as tarefas no Trello: {sanitize_error_message(exc)}",
        }


def update_task_status(task_identifier: str, new_status: str) -> dict[str, Any]:
    """Move uma tarefa (por ID ou nome) entre 'A fazer', 'Em andamento' e 'Concluído'.

    Se houver mais de um cartão com o mesmo nome, não altera nenhum cartão e retorna
    todas as opções encontradas para o usuário escolher pelo ID.

    Args:
        task_identifier: ID exato do cartão ou nome da tarefa.
        new_status: Status de destino (aceita sinônimos e variações sem acento,
            como "pendente", "fazendo", "começado", "concluido", "finalizado", "feito").

    Returns:
        Dicionário estruturado com o resultado da movimentação ou opções em caso de ambiguidade.
    """
    clean_identifier = (task_identifier or "").strip()
    if not clean_identifier:
        return {
            "success": False,
            "error_code": "invalid_input",
            "message": "Informe o nome ou o ID da tarefa que deseja atualizar.",
        }

    try:
        canonical_target = normalize_status(new_status, allow_all=False)
    except ValueError as exc:
        return {
            "success": False,
            "error_code": "invalid_status",
            "message": sanitize_error_message(exc),
        }

    try:
        service = get_trello_service()
        board = service.get_board()
        target_list = service.resolve_list(canonical_target, board=board)
        matches, suggestions = service.find_cards(clean_identifier, board=board)

        if not matches:
            response: dict[str, Any] = {
                "success": False,
                "error_code": "task_not_found",
                "message": f"Nenhuma tarefa aberta foi encontrada com o identificador '{clean_identifier}'.",
            }
            if suggestions:
                response["sugestoes"] = suggestions
                response["message"] += " Foram encontradas tarefas com nomes parecidos; informe o nome exato ou o ID."
            return response

        if len(matches) > 1:
            options = [service.serialize_card(card, lst) for card, lst in matches]
            return {
                "success": False,
                "error_code": "ambiguous_task",
                "message": (
                    f"Foram encontradas {len(options)} tarefas com o nome '{clean_identifier}'. "
                    "Nenhuma alteração foi feita. Peça ao usuário para confirmar qual tarefa "
                    "deseja mover informando o ID correspondente."
                ),
                "opcoes": options,
            }

        card, origin_list = matches[0]
        if getattr(origin_list, "id", None) == getattr(target_list, "id", None):
            return {
                "success": True,
                "already_in_status": True,
                "task": service.serialize_card(card, origin_list),
                "message": (
                    f"A tarefa '{card.name}' (ID: {card.id}) já está na lista '{target_list.name}'."
                ),
            }

        service.move_card(card, target_list)
        return {
            "success": True,
            "already_in_status": False,
            "task": {
                **service.serialize_card(card, target_list),
                "status_anterior": origin_list.name,
                "status_novo": target_list.name,
            },
            "message": (
                f"Tarefa '{card.name}' (ID: {card.id}) movida de "
                f"'{origin_list.name}' para '{target_list.name}'."
            ),
        }
    except TrelloServiceError as exc:
        return {
            "success": False,
            "error_code": "trello_service_error",
            "message": sanitize_error_message(exc),
        }
    except Exception as exc:
        return {
            "success": False,
            "error_code": "trello_api_error",
            "message": f"Não foi possível atualizar o status da tarefa no Trello: {sanitize_error_message(exc)}",
        }


def archive_task(
    task_identifier: str,
    confirm_archive: bool = False,
    confirmed_card_id: str = "",
) -> dict[str, Any]:
    """Arquiva (fecha) uma tarefa no Trello sem jamais excluí-la permanentemente.

    Exige confirmação explícita vinculada ao ID exato do cartão selecionado:
    - Na primeira chamada (com `confirm_archive=False` ou sem `confirmed_card_id`
      correspondente), apenas localiza o cartão e retorna os dados para solicitar
      confirmação explícita ao usuário, sem alterar nada no Trello.
    - Somente após confirmação explícita do usuário na conversa, chame novamente com
      `confirm_archive=True` e `confirmed_card_id` igual ao ID do cartão confirmado.

    Args:
        task_identifier: ID exato do cartão ou nome da tarefa.
        confirm_archive: Deve ser True apenas após confirmação explícita do usuário.
        confirmed_card_id: ID do cartão que o usuário confirmou explicitamente arquivar.

    Returns:
        Dicionário estruturado com pedido de confirmação, opções em caso de ambiguidade
        ou confirmação real de arquivamento.
    """
    clean_identifier = (task_identifier or "").strip()
    clean_confirmed_id = (confirmed_card_id or "").strip()

    if not clean_identifier:
        return {
            "success": False,
            "error_code": "invalid_input",
            "message": "Informe o nome ou o ID da tarefa que deseja arquivar.",
        }

    try:
        service = get_trello_service()
        board = service.get_board()
        matches, suggestions = service.find_cards(clean_identifier, board=board)

        if not matches:
            response: dict[str, Any] = {
                "success": False,
                "error_code": "task_not_found",
                "message": f"Nenhuma tarefa aberta foi encontrada com o identificador '{clean_identifier}'.",
            }
            if suggestions:
                response["sugestoes"] = suggestions
                response["message"] += " Foram encontradas tarefas com nomes parecidos; informe o nome exato ou o ID."
            return response

        if len(matches) > 1:
            options = [service.serialize_card(card, lst) for card, lst in matches]
            return {
                "success": False,
                "error_code": "ambiguous_task",
                "message": (
                    f"Foram encontradas {len(options)} tarefas com o nome '{clean_identifier}'. "
                    "Nenhum cartão foi arquivado. Peça ao usuário para indicar qual ID deseja arquivar "
                    "e confirmar explicitamente o arquivamento."
                ),
                "opcoes": options,
            }

        card, origin_list = matches[0]
        card_data = service.serialize_card(card, origin_list)
        card_id = str(card_data["id"]).strip()

        if not confirm_archive or clean_confirmed_id != card_id:
            return {
                "success": False,
                "requires_confirmation": True,
                "error_code": "confirmation_required",
                "cartao_selecionado": card_data,
                "message": (
                    f"Confirmação obrigatória antes de arquivar: localize e confirme com o usuário "
                    f"se deseja arquivar (não excluir permanentemente) o cartão '{card_data['nome']}' "
                    f"(ID: {card_id}, status atual: '{card_data['status']}'). "
                    "Somente após confirmação explícita do usuário, chame archive_task novamente com "
                    f"confirm_archive=True e confirmed_card_id='{card_id}'."
                ),
            }

        service.archive_card(card)
        return {
            "success": True,
            "archived": True,
            "deleted_permanently": False,
            "task": card_data,
            "message": (
                f"Tarefa '{card_data['nome']}' (ID: {card_id}) arquivada com sucesso no Trello "
                "(o cartão foi apenas arquivado, sem exclusão permanente)."
            ),
        }
    except TrelloServiceError as exc:
        return {
            "success": False,
            "error_code": "trello_service_error",
            "message": sanitize_error_message(exc),
        }
    except Exception as exc:
        return {
            "success": False,
            "error_code": "trello_api_error",
            "message": f"Não foi possível arquivar a tarefa no Trello: {sanitize_error_message(exc)}",
        }
