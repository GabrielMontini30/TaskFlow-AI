"""Testes automatizados do TaskFlow AI com mocks (sem consumir Gemini nem Trello)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

import pytest

from taskflow_agent import agent as agent_module
from taskflow_agent import tools
from taskflow_agent.trello_service import (
    TrelloAmbiguousBoardError,
    TrelloAmbiguousListError,
    TrelloBoardNotFoundError,
    TrelloConfigurationError,
    TrelloListNotFoundError,
    TrelloService,
    format_card_due,
    normalize_status,
    parse_due_date,
    sanitize_error_message,
)


@dataclass
class FakeCard:
    id: str
    name: str
    desc: str = ""
    due: Optional[str] = None
    closed: bool = False
    _parent_list: Optional["FakeList"] = field(default=None, repr=False)
    _board: Optional["FakeBoard"] = field(default=None, repr=False)
    deleted: bool = False

    def change_list(self, list_id: str) -> None:
        if self._board is None or self._parent_list is None:
            raise RuntimeError("Card desconectado do quadro fake.")
        target = next((lst for lst in self._board.lists if lst.id == list_id), None)
        if target is None:
            raise RuntimeError(f"Lista destino {list_id} inexistente.")
        self._parent_list.cards.remove(self)
        target.cards.append(self)
        self._parent_list = target

    def set_closed(self, closed: bool) -> None:
        self.closed = closed

    def delete(self) -> None:
        self.deleted = True
        raise AssertionError("Exclusão permanente (delete) nunca deve ser chamada!")


@dataclass
class FakeList:
    id: str
    name: str
    closed: bool = False
    cards: list[FakeCard] = field(default_factory=list)
    _board: Optional["FakeBoard"] = field(default=None, repr=False)
    _card_seq: int = 0

    def list_cards(self, card_filter: str = "open") -> list[FakeCard]:
        if card_filter == "open":
            return [c for c in self.cards if not c.closed]
        return list(self.cards)

    def add_card(self, name: str, desc: str = "", due: str = "null") -> FakeCard:
        self._card_seq += 1
        card_id = f"card-{self.id}-{self._card_seq}"
        card = FakeCard(
            id=card_id,
            name=name,
            desc=desc or "",
            due=None if due in (None, "", "null") else due,
            closed=False,
            _parent_list=self,
            _board=self._board,
        )
        self.cards.append(card)
        return card


@dataclass
class FakeBoard:
    id: str
    name: str
    closed: bool = False
    lists: list[FakeList] = field(default_factory=list)

    def __post_init__(self) -> None:
        for lst in self.lists:
            lst._board = self
            for card in lst.cards:
                card._parent_list = lst
                card._board = self

    def list_lists(self, list_filter: str = "all") -> list[FakeList]:
        if list_filter == "open":
            return [lst for lst in self.lists if not lst.closed]
        return list(self.lists)


class FakeTrelloClient:
    def __init__(self, boards: list[FakeBoard]) -> None:
        self.boards = boards

    def list_boards(self, board_filter: str = "all") -> list[FakeBoard]:
        if board_filter == "open":
            return [b for b in self.boards if not b.closed]
        return list(self.boards)


def build_default_board(with_cards: bool = True) -> FakeBoard:
    todo = FakeList(id="list-todo", name="A fazer")
    doing = FakeList(id="list-doing", name="Em andamento")
    done = FakeList(id="list-done", name="Concluído")
    board = FakeBoard(id="board-1", name="DIO", lists=[todo, doing, done])

    if with_cards:
        c1 = FakeCard(
            id="card-1",
            name="Estudar ADK",
            desc="Ler documentação do Google ADK",
            due="2026-12-11T15:00:00.000Z",
            _parent_list=todo,
            _board=board,
        )
        c2 = FakeCard(
            id="card-2",
            name="Implementar testes",
            desc="Criar testes unitários com pytest",
            due=None,
            _parent_list=doing,
            _board=board,
        )
        c3 = FakeCard(
            id="card-3",
            name="Configurar ambiente",
            desc="Criar .venv e requirements.txt",
            due="2026-12-10T15:00:00.000Z",
            _parent_list=done,
            _board=board,
        )
        todo.cards.append(c1)
        doing.cards.append(c2)
        done.cards.append(c3)
    return board


@pytest.fixture
def fake_service(monkeypatch: pytest.MonkeyPatch) -> TrelloService:
    monkeypatch.setenv("APP_TIMEZONE", "America/Sao_Paulo")
    monkeypatch.setenv("TRELLO_BOARD_NAME", "DIO")
    monkeypatch.delenv("TRELLO_LIST_TODO", raising=False)
    monkeypatch.delenv("TRELLO_LIST_DOING", raising=False)
    monkeypatch.delenv("TRELLO_LIST_DONE", raising=False)

    board = build_default_board(with_cards=True)
    service = TrelloService(client=FakeTrelloClient([board]), board_name="DIO")
    monkeypatch.setattr(tools, "get_trello_service", lambda: service)
    return service


# ---------------------------------------------------------------------------
# 1. Normalização de status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_status", "expected"),
    [
        ("A fazer", "a_fazer"),
        ("  a   fazer  ", "a_fazer"),
        ("pendente", "a_fazer"),
        ("PENDENTES", "a_fazer"),
        ("To Do", "a_fazer"),
        ("Em andamento", "em_andamento"),
        ("fazendo", "em_andamento"),
        ("iniciado", "em_andamento"),
        ("começado", "em_andamento"),
        ("comecado", "em_andamento"),
        ("  DOING ", "em_andamento"),
        ("Concluído", "concluido"),
        ("concluido", "concluido"),
        ("FINALIZADO", "concluido"),
        ("feito", "concluido"),
        ("terminado", "concluido"),
        ("done", "concluido"),
    ],
)
def test_normalize_status_aliases_and_accents(raw_status: str, expected: str) -> None:
    assert normalize_status(raw_status) == expected


def test_comecado_is_never_confused_with_a_fazer() -> None:
    assert normalize_status("Começado") == "em_andamento"
    assert normalize_status("comecado") != "a_fazer"
    assert normalize_status("iniciado") == "em_andamento"


def test_normalize_status_all_and_invalid() -> None:
    assert normalize_status("todas", allow_all=True) == "todas"
    assert normalize_status("   ", allow_all=True) == "todas"
    with pytest.raises(ValueError):
        normalize_status("todas", allow_all=False)
    with pytest.raises(ValueError):
        normalize_status("em revisao", allow_all=True)


# ---------------------------------------------------------------------------
# 2. Datas e fuso horário
# ---------------------------------------------------------------------------


def test_get_current_date_uses_configured_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TIMEZONE", "America/Sao_Paulo")
    fixed_now = datetime(2026, 12, 10, 22, 30, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(tools, "get_current_datetime", lambda: fixed_now)

    result = tools.get_current_date()
    assert result["success"] is True
    assert result["date_iso"] == "2026-12-10"
    assert result["date_br"] == "10/12/2026"
    assert result["weekday"] == "quinta-feira"
    assert result["timezone"] == "America/Sao_Paulo"


def test_get_current_date_invalid_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TIMEZONE", "Fuso/Inexistente")
    result = tools.get_current_date()
    assert result["success"] is False
    assert result["error_code"] == "timezone_error"


def test_parse_due_date_relative_late_night_preserves_local_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_TIMEZONE", "America/Sao_Paulo")
    # 22:30 em São Paulo já é dia 11/12 em UTC, mas "hoje" deve continuar 10/12
    # e "amanhã" deve ser 11/12 (12:00 local -> 15:00Z).
    ref = datetime(2026, 12, 10, 22, 30, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))

    hoje = parse_due_date("hoje", reference_now=ref)
    assert hoje is not None
    assert hoje["due_local_date"] == "2026-12-10"
    assert hoje["due_utc_iso"] == "2026-12-10T15:00:00.000Z"
    assert hoje["used_default_time"] is True

    amanha = parse_due_date("amanhã", reference_now=ref)
    assert amanha is not None
    assert amanha["due_local_date"] == "2026-12-11"
    assert amanha["due_utc_iso"] == "2026-12-11T15:00:00.000Z"
    assert amanha["used_default_time"] is True

    amanha_com_hora = parse_due_date("amanhã às 18:45", reference_now=ref)
    assert amanha_com_hora is not None
    assert amanha_com_hora["due_local_display"] == "11/12/2026 18:45"
    assert amanha_com_hora["due_utc_iso"] == "2026-12-11T21:45:00.000Z"
    assert amanha_com_hora["used_default_time"] is False


def test_parse_due_date_formats_and_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TIMEZONE", "America/Sao_Paulo")

    parsed_br = parse_due_date("15/12/2026")
    assert parsed_br is not None
    assert parsed_br["due_local_date"] == "2026-12-15"
    assert parsed_br["due_utc_iso"] == "2026-12-15T15:00:00.000Z"

    # Horário noturno local vira dia seguinte em UTC, mas volta para 15/12 no fuso local
    parsed_night = parse_due_date("2026-12-15 23:30")
    assert parsed_night is not None
    assert parsed_night["due_utc_iso"] == "2026-12-16T02:30:00.000Z"
    roundtrip = format_card_due(parsed_night["due_utc_iso"])
    assert roundtrip["prazo_data_local"] == "2026-12-15"
    assert roundtrip["prazo_local"] == "15/12/2026 23:30"


@pytest.mark.parametrize("bad_date", ["31/02/2026", "2026-13-40", "proxima sexta talvez", "99-99-9999"])
def test_parse_due_date_invalid_raises(bad_date: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TIMEZONE", "America/Sao_Paulo")
    with pytest.raises(ValueError):
        parse_due_date(bad_date)


# ---------------------------------------------------------------------------
# 3. Criação de tarefas
# ---------------------------------------------------------------------------


def test_create_task_success_with_relative_due_date(
    fake_service: TrelloService, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixed_now = datetime(2026, 12, 10, 9, 0, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
    monkeypatch.setattr(
        "taskflow_agent.trello_service.get_current_datetime",
        lambda now=None: fixed_now if now is None else now,
    )

    result = tools.create_task(
        name="Revisar PR",
        description="Conferir testes e README",
        due_date="amanhã",
    )
    assert result["success"] is True
    assert result["task"]["id"].startswith("card-list-todo-")
    assert result["task"]["nome"] == "Revisar PR"
    assert result["task"]["status"] == "A fazer"
    assert result["task"]["prazo_data_local"] == "2026-12-11"
    assert result["task"]["prazo_utc"] == "2026-12-11T15:00:00.000Z"
    assert result["task"]["horario_padrao_aplicado"] is True


def test_create_multiple_tasks_and_without_due_date(fake_service: TrelloService) -> None:
    r1 = tools.create_task(name="Tarefa A", description="Primeira")
    r2 = tools.create_task(name="Tarefa B", description="Segunda", due_date="2026-12-20")

    assert r1["success"] is True
    assert r1["task"]["prazo_local"] is None
    assert r2["success"] is True
    assert r1["task"]["id"] != r2["task"]["id"]


def test_create_task_invalid_name_and_invalid_date(fake_service: TrelloService) -> None:
    empty_name = tools.create_task(name="   ")
    assert empty_name["success"] is False
    assert empty_name["error_code"] == "invalid_input"

    bad_due = tools.create_task(name="Pagar conta", due_date="31/02/2026")
    assert bad_due["success"] is False
    assert bad_due["error_code"] == "invalid_due_date"


# ---------------------------------------------------------------------------
# 4. Listagem e filtro
# ---------------------------------------------------------------------------


def test_list_tasks_all_and_filtered(fake_service: TrelloService) -> None:
    all_res = tools.list_tasks("todas")
    assert all_res["success"] is True
    assert all_res["total"] == 3
    names = {t["nome"] for t in all_res["tarefas"]}
    assert names == {"Estudar ADK", "Implementar testes", "Configurar ambiente"}

    todo_res = tools.list_tasks("pendente")
    assert todo_res["success"] is True
    assert todo_res["total"] == 1
    assert todo_res["tarefas"][0]["nome"] == "Estudar ADK"

    doing_res = tools.list_tasks("começado")
    assert doing_res["success"] is True
    assert doing_res["total"] == 1
    assert doing_res["tarefas"][0]["nome"] == "Implementar testes"

    done_res = tools.list_tasks("concluido")
    assert done_res["success"] is True
    assert done_res["total"] == 1
    assert done_res["tarefas"][0]["nome"] == "Configurar ambiente"


def test_list_tasks_empty_and_invalid_status(monkeypatch: pytest.MonkeyPatch) -> None:
    empty_board = build_default_board(with_cards=False)
    service = TrelloService(client=FakeTrelloClient([empty_board]), board_name="DIO")
    monkeypatch.setattr(tools, "get_trello_service", lambda: service)

    empty_all = tools.list_tasks("todas")
    assert empty_all["success"] is True
    assert empty_all["total"] == 0
    assert empty_all["tarefas"] == []
    assert "Nenhuma tarefa" in empty_all["message"]

    empty_filtered = tools.list_tasks("pendente")
    assert empty_filtered["success"] is True
    assert empty_filtered["total"] == 0
    assert "A fazer" in empty_filtered["message"]

    invalid = tools.list_tasks("cancelada")
    assert invalid["success"] is False
    assert invalid["error_code"] == "invalid_status"


# ---------------------------------------------------------------------------
# 5. Movimentação, tarefa inexistente e nomes duplicados
# ---------------------------------------------------------------------------


def test_update_task_status_lifecycle_and_no_accent(fake_service: TrelloService) -> None:
    move_doing = tools.update_task_status("Estudar ADK", "comecado")
    assert move_doing["success"] is True
    assert move_doing["task"]["status_anterior"] == "A fazer"
    assert move_doing["task"]["status_novo"] == "Em andamento"

    move_done = tools.update_task_status("Estudar ADK", "concluido")
    assert move_done["success"] is True
    assert move_done["task"]["status_anterior"] == "Em andamento"
    assert move_done["task"]["status_novo"] == "Concluído"

    already_done = tools.update_task_status("card-1", "finalizado")
    assert already_done["success"] is True
    assert already_done["already_in_status"] is True


def test_update_task_status_not_found_and_invalid_status(fake_service: TrelloService) -> None:
    not_found = tools.update_task_status("Tarefa Fantasma", "em andamento")
    assert not_found["success"] is False
    assert not_found["error_code"] == "task_not_found"

    invalid = tools.update_task_status("Estudar ADK", "bloqueado")
    assert invalid["success"] is False
    assert invalid["error_code"] == "invalid_status"


def test_update_task_status_duplicate_names_requests_clarification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    board = build_default_board(with_cards=False)
    todo, doing = board.lists[0], board.lists[1]
    c1 = FakeCard(id="dup-1", name="Enviar relatório", _parent_list=todo, _board=board)
    c2 = FakeCard(id="dup-2", name="enviar relatorio", _parent_list=doing, _board=board)
    todo.cards.append(c1)
    doing.cards.append(c2)

    service = TrelloService(client=FakeTrelloClient([board]), board_name="DIO")
    monkeypatch.setattr(tools, "get_trello_service", lambda: service)

    ambiguous = tools.update_task_status("Enviar relatório", "concluido")
    assert ambiguous["success"] is False
    assert ambiguous["error_code"] == "ambiguous_task"
    assert len(ambiguous["opcoes"]) == 2
    assert {opt["id"] for opt in ambiguous["opcoes"]} == {"dup-1", "dup-2"}
    # Nenhum cartão foi movido antes do esclarecimento
    assert len(board.lists[2].cards) == 0

    # Informando o ID exato resolve a ambiguidade e move apenas o cartão escolhido
    resolved = tools.update_task_status("dup-2", "concluido")
    assert resolved["success"] is True
    assert resolved["task"]["id"] == "dup-2"
    assert len(board.lists[2].cards) == 1
    assert board.lists[2].cards[0].id == "dup-2"


# ---------------------------------------------------------------------------
# 6. Arquivamento seguro (exigindo confirmação vinculada ao cartão)
# ---------------------------------------------------------------------------


def test_archive_task_requires_explicit_confirmation_bound_to_card_id(
    fake_service: TrelloService,
) -> None:
    # Sem confirmação -> não arquiva
    step1 = tools.archive_task("Estudar ADK")
    assert step1["success"] is False
    assert step1["requires_confirmation"] is True
    assert step1["error_code"] == "confirmation_required"
    assert step1["cartao_selecionado"]["id"] == "card-1"

    # confirm_archive=True mas com ID errado/ausente -> continua bloqueado
    wrong_id = tools.archive_task("Estudar ADK", confirm_archive=True, confirmed_card_id="outro-id")
    assert wrong_id["success"] is False
    assert wrong_id["requires_confirmation"] is True

    # Verifica que o cartão continua aberto na lista
    listed = tools.list_tasks("a fazer")
    assert listed["total"] == 1

    # Com confirmação explícita vinculada ao ID correto -> arquiva sem excluir
    confirmed = tools.archive_task("Estudar ADK", confirm_archive=True, confirmed_card_id="card-1")
    assert confirmed["success"] is True
    assert confirmed["archived"] is True
    assert confirmed["deleted_permanently"] is False

    listed_after = tools.list_tasks("a fazer")
    assert listed_after["total"] == 0


def test_archive_task_duplicate_and_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    board = build_default_board(with_cards=False)
    todo = board.lists[0]
    todo.cards.append(FakeCard(id="d1", name="Pagar boleto", _parent_list=todo, _board=board))
    todo.cards.append(FakeCard(id="d2", name="Pagar boleto", _parent_list=todo, _board=board))

    service = TrelloService(client=FakeTrelloClient([board]), board_name="DIO")
    monkeypatch.setattr(tools, "get_trello_service", lambda: service)

    amb = tools.archive_task("Pagar boleto", confirm_archive=True, confirmed_card_id="d1")
    assert amb["success"] is False
    assert amb["error_code"] == "ambiguous_task"
    assert all(not c.closed for c in todo.cards)

    missing = tools.archive_task("Inexistente", confirm_archive=True, confirmed_card_id="x")
    assert missing["success"] is False
    assert missing["error_code"] == "task_not_found"


# ---------------------------------------------------------------------------
# 7. Falhas de API, sanitização de segredos e validação de quadros/listas
# ---------------------------------------------------------------------------


def test_api_failure_never_claims_success_and_sanitizes_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_secret = "ATTAsupersecrettoken1234567890"
    fake_key = "mysecretkey99999"
    monkeypatch.setenv("TRELLO_TOKEN", fake_secret)
    monkeypatch.setenv("TRELLO_API_KEY", fake_key)

    class BrokenClient:
        def list_boards(self, board_filter: str = "open") -> list[Any]:
            raise RuntimeError(
                f"401 Unauthorized for https://api.trello.com/1/members/me/boards?key={fake_key}&token={fake_secret}"
            )

    broken_service = TrelloService(client=BrokenClient(), board_name="DIO")
    monkeypatch.setattr(tools, "get_trello_service", lambda: broken_service)

    for res in (
        tools.create_task("Testar falha"),
        tools.list_tasks("todas"),
        tools.update_task_status("card-1", "concluido"),
        tools.archive_task("card-1"),
    ):
        assert res["success"] is False
        assert fake_secret not in res["message"]
        assert fake_key not in res["message"]
        assert "[REDACTED]" in res["message"]


def test_ambiguous_board_and_missing_board_errors() -> None:
    b1 = FakeBoard(id="b1", name="DIO")
    b2 = FakeBoard(id="b2", name="DIO")
    svc_ambiguous = TrelloService(client=FakeTrelloClient([b1, b2]), board_name="DIO")
    with pytest.raises(TrelloAmbiguousBoardError):
        svc_ambiguous.get_board()

    svc_missing = TrelloService(client=FakeTrelloClient([FakeBoard(id="b3", name="Outro")]), board_name="DIO")
    with pytest.raises(TrelloBoardNotFoundError) as exc_info:
        svc_missing.get_board()
    assert "Outro" in str(exc_info.value)


def test_custom_list_mapping_and_missing_list_guidance(monkeypatch: pytest.MonkeyPatch) -> None:
    board = FakeBoard(
        id="b-custom",
        name="DIO",
        lists=[
            FakeList(id="l1", name="Backlog"),
            FakeList(id="l2", name="Executando Agora"),
            FakeList(id="l3", name="Entregue"),
        ],
    )
    svc = TrelloService(client=FakeTrelloClient([board]), board_name="DIO")

    with pytest.raises(TrelloListNotFoundError) as exc_info:
        svc.resolve_list("a_fazer", board=board)
    assert "TRELLO_LIST_TODO" in str(exc_info.value)
    assert "Backlog" in str(exc_info.value)

    monkeypatch.setenv("TRELLO_LIST_TODO", "Backlog")
    monkeypatch.setenv("TRELLO_LIST_DOING", "Executando Agora")
    monkeypatch.setenv("TRELLO_LIST_DONE", "Entregue")
    assert svc.resolve_list("a_fazer", board=board).id == "l1"
    assert svc.resolve_list("em_andamento", board=board).id == "l2"
    assert svc.resolve_list("concluido", board=board).id == "l3"


def test_missing_trello_credentials_raises_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("taskflow_agent.trello_service.load_project_env", lambda: False)
    monkeypatch.delenv("TRELLO_API_KEY", raising=False)
    monkeypatch.delenv("TRELLO_API_SECRET", raising=False)
    monkeypatch.delenv("TRELLO_TOKEN", raising=False)

    svc = TrelloService(client=None, board_name="DIO")
    with pytest.raises(TrelloConfigurationError):
        svc.get_board()


def test_sanitize_error_message_scrubs_bearer_and_api_keys() -> None:
    raw = "Authorization: Bearer abc.def.ghi token=XYZ123456789 AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz12"
    sanitized = sanitize_error_message(raw)
    assert "abc.def.ghi" not in sanitized
    assert "XYZ123456789" not in sanitized
    assert "AIzaSy" not in sanitized


def test_root_agent_registers_all_five_tools() -> None:
    tool_names = [fn.__name__ for fn in agent_module.root_agent.tools]
    assert tool_names == [
        "get_current_date",
        "create_task",
        "list_tasks",
        "update_task_status",
        "archive_task",
    ]


def test_ambiguous_list_error_is_raised() -> None:
    board = FakeBoard(
        id="b-dup-list",
        name="DIO",
        lists=[
            FakeList(id="l1", name="A fazer"),
            FakeList(id="l2", name="To Do"),
        ],
    )
    svc = TrelloService(client=FakeTrelloClient([board]), board_name="DIO")
    with pytest.raises(TrelloAmbiguousListError) as exc_info:
        svc.resolve_list("a_fazer", board=board)
    assert "TRELLO_LIST_TODO" in str(exc_info.value)


def test_adk_web_discovers_taskflow_agent() -> None:
    from fastapi.testclient import TestClient
    from google.adk.cli.fast_api import get_fast_api_app
    from taskflow_agent.trello_service import PROJECT_ROOT

    app = get_fast_api_app(agents_dir=str(PROJECT_ROOT), web=True)
    client = TestClient(app)
    response = client.get("/list-apps")
    assert response.status_code == 200
    assert "taskflow_agent" in response.json()
