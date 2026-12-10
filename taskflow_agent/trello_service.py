"""Camada de acesso ao Trello, normalização de status e tratamento de datas/fuso.

Centraliza a autenticação no Trello, descoberta segura de quadros e listas,
normalização de status em português/inglês, conversão de prazos com fuso horário
consciente (timezone-aware) e sanitização de mensagens de erro para evitar
vazamento de credenciais.
"""

from __future__ import annotations

import os
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
from trello import TrelloClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

DEFAULT_TIMEZONE = "America/Sao_Paulo"
DEFAULT_BOARD_NAME = "DIO"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

# Horário local padrão aplicado quando o usuário informa apenas a data (sem hora).
# 12:00 no fuso local evita deslocamento de dia ao converter para UTC (ex.: 12:00-03:00 -> 15:00Z).
DEFAULT_DUE_HOUR = 12
DEFAULT_DUE_MINUTE = 0

CANONICAL_STATUS_LABELS: dict[str, str] = {
    "a_fazer": "A fazer",
    "em_andamento": "Em andamento",
    "concluido": "Concluído",
}

STATUS_ENV_OVERRIDES: dict[str, str] = {
    "a_fazer": "TRELLO_LIST_TODO",
    "em_andamento": "TRELLO_LIST_DOING",
    "concluido": "TRELLO_LIST_DONE",
}

# Mapeamento de sinônimos aceitos nos comandos do usuário.
# Atenção: "começado" / "iniciado" pertencem exclusivamente a "em_andamento",
# nunca a "a_fazer".
STATUS_ALIASES: dict[str, str] = {
    "a fazer": "a_fazer",
    "afazer": "a_fazer",
    "pendente": "a_fazer",
    "pendentes": "a_fazer",
    "to do": "a_fazer",
    "todo": "a_fazer",
    "por fazer": "a_fazer",
    "fazer": "a_fazer",
    "nao iniciado": "a_fazer",
    "nao iniciada": "a_fazer",
    "em andamento": "em_andamento",
    "andamento": "em_andamento",
    "fazendo": "em_andamento",
    "iniciado": "em_andamento",
    "iniciada": "em_andamento",
    "comecado": "em_andamento",
    "comecada": "em_andamento",
    "doing": "em_andamento",
    "in progress": "em_andamento",
    "em progresso": "em_andamento",
    "progresso": "em_andamento",
    "executando": "em_andamento",
    "concluido": "concluido",
    "concluida": "concluido",
    "concluidos": "concluido",
    "concluidas": "concluido",
    "finalizado": "concluido",
    "finalizada": "concluido",
    "finalizados": "concluido",
    "finalizadas": "concluido",
    "feito": "concluido",
    "feita": "concluido",
    "feitos": "concluido",
    "feitas": "concluido",
    "terminado": "concluido",
    "terminada": "concluido",
    "terminados": "concluido",
    "terminadas": "concluido",
    "done": "concluido",
    "pronto": "concluido",
    "pronta": "concluido",
    "completo": "concluido",
    "completa": "concluido",
}

ALL_STATUS_ALIASES: set[str] = {"", "todas", "todos", "tudo", "all"}

# Nomes de listas reconhecidos por padrão no quadro do Trello.
LIST_NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "a_fazer": ("a fazer", "afazer", "to do", "todo", "pendente", "pendentes"),
    "em_andamento": (
        "em andamento",
        "andamento",
        "fazendo",
        "doing",
        "in progress",
        "em progresso",
        "comecado",
        "iniciado",
    ),
    "concluido": (
        "concluido",
        "concluidos",
        "done",
        "finalizado",
        "feito",
        "terminado",
    ),
}

NO_DUE_DATE_VALUES: set[str] = {"", "nenhum", "nenhuma", "sem prazo", "null", "none", "-"}

WEEKDAYS_PT: tuple[str, ...] = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)

SENSITIVE_ENV_VARS: tuple[str, ...] = (
    "GOOGLE_API_KEY",
    "TRELLO_API_KEY",
    "TRELLO_API_SECRET",
    "TRELLO_TOKEN",
)


class TrelloServiceError(Exception):
    """Erro base da camada de integração com o Trello."""


class TrelloConfigurationError(TrelloServiceError):
    """Erro de configuração de credenciais ou variáveis de ambiente."""


class TrelloBoardNotFoundError(TrelloServiceError):
    """Quadro configurado não foi encontrado no Trello."""


class TrelloAmbiguousBoardError(TrelloServiceError):
    """Mais de um quadro aberto corresponde ao nome configurado."""


class TrelloListNotFoundError(TrelloServiceError):
    """Lista correspondente ao status desejado não existe no quadro."""


class TrelloAmbiguousListError(TrelloServiceError):
    """Mais de uma lista aberta corresponde ao mesmo status."""


def load_project_env() -> bool:
    """Carrega explicitamente o arquivo .env na raiz do projeto, se existir."""
    if ENV_PATH.is_file():
        return bool(load_dotenv(dotenv_path=ENV_PATH, override=False))
    return False


def normalize_text(value: str) -> str:
    """Normaliza texto removendo acentos, espaços extras e diferenciando caixa."""
    if not isinstance(value, str):
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(without_accents.strip().lower().split())


def normalize_status(status: str, allow_all: bool = False) -> str:
    """Normaliza um status textual para o identificador canônico interno.

    Args:
        status: Texto informado pelo usuário (ex.: "pendente", "começado", "concluido").
        allow_all: Quando True, aceita também "todas"/"todos"/"all"/vazio.

    Returns:
        Chave canônica: "a_fazer", "em_andamento", "concluido" ou "todas".

    Raises:
        ValueError: Se o status informado não corresponder a nenhum status válido.
    """
    normalized = normalize_text(status or "")
    if allow_all and normalized in ALL_STATUS_ALIASES:
        return "todas"

    canonical = STATUS_ALIASES.get(normalized)
    if canonical:
        return canonical

    accepted = "'A fazer', 'Em andamento' ou 'Concluído'"
    if allow_all:
        accepted = "'todas', " + accepted
    raise ValueError(
        f"Status inválido: '{status}'. Utilize um dos valores aceitos: {accepted} "
        "(sinônimos como pendente, fazendo, iniciado, começado, finalizado, feito e terminado também são aceitos)."
    )


def sanitize_error_message(error: Exception | str) -> str:
    """Remove credenciais, tokens e chaves de API de mensagens de erro."""
    text = str(error) if error is not None else "Erro desconhecido."
    if not text.strip():
        return "Erro inesperado ao comunicar com o serviço externo."

    for var_name in SENSITIVE_ENV_VARS:
        secret_value = os.getenv(var_name, "").strip()
        if secret_value and len(secret_value) >= 6:
            text = text.replace(secret_value, "[REDACTED]")

    # Sanitiza parâmetros de URL e tokens padrão do Trello/OAuth/Bearer.
    text = re.sub(
        r"(?i)(key|token|api_key|api_secret|oauth_token|secret|password|apikey)\s*([=:])\s*[^\s&'\",;\]}]+",
        r"\1\2[REDACTED]",
        text,
    )
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", text)
    text = re.sub(r"\bATTA[A-Za-z0-9]{12,}\b", "[REDACTED]", text)
    text = re.sub(r"\bAIza[0-9A-Za-z_\-]{20,}\b", "[REDACTED]", text)
    return text.strip()


def get_timezone_name() -> str:
    """Retorna o nome do fuso horário configurado em APP_TIMEZONE."""
    load_project_env()
    return os.getenv("APP_TIMEZONE", "").strip() or DEFAULT_TIMEZONE


def get_app_timezone() -> ZoneInfo:
    """Retorna o objeto ZoneInfo correspondente a APP_TIMEZONE."""
    tz_name = get_timezone_name()
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Fuso horário inválido em APP_TIMEZONE: '{tz_name}'. "
            "Use um identificador IANA válido, como 'America/Sao_Paulo'."
        ) from exc


def get_current_datetime(now: Optional[datetime] = None) -> datetime:
    """Retorna a data e hora atual com fuso horário consciente."""
    tz = get_app_timezone()
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def _parse_time_component(time_str: str) -> time:
    """Converte HH:MM ou HH:MM:SS para objeto time."""
    cleaned = time_str.strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(cleaned, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"Horário inválido: '{time_str}'. Use o formato HH:MM (ex.: 14:30).")


def parse_due_date(
    due_date: Optional[str],
    reference_now: Optional[datetime] = None,
) -> Optional[dict[str, Any]]:
    """Interpreta uma data de vencimento com fuso horário consciente e converte para UTC.

    Suporta expressões relativas ("hoje", "amanhã", "depois de amanhã", com hora opcional),
    datas locais ("YYYY-MM-DD", "DD/MM/YYYY", "YYYY/MM/DD", com ou sem horário) e
    timestamps ISO-8601 com fuso horário explícito.

    Quando nenhum horário é fornecido, aplica o horário local padrão documentado
    (12:00 no fuso configurado em APP_TIMEZONE) antes de converter para UTC e verifica
    se a data local após conversão coincide com a data pretendida.
    """
    if due_date is None:
        return None

    raw = due_date.strip()
    normalized = normalize_text(raw)
    if normalized in NO_DUE_DATE_VALUES:
        return None

    tz = get_app_timezone()
    tz_name = get_timezone_name()
    now_local = get_current_datetime(reference_now)

    dt_local: Optional[datetime] = None
    expected_local_date: Optional[date] = None
    used_default_time = False

    # 1. Expressões relativas: hoje, amanhã, depois de amanhã (com hora opcional)
    relative_match = re.fullmatch(
        r"(hoje|today|amanha|tomorrow|depois de amanha)(?:\s+(?:as\s+)?(\d{1,2}:\d{2}(?::\d{2})?))?",
        normalized,
    )
    if relative_match:
        keyword, time_part = relative_match.groups()
        day_offset = {
            "hoje": 0,
            "today": 0,
            "amanha": 1,
            "tomorrow": 1,
            "depois de amanha": 2,
        }[keyword]
        expected_local_date = now_local.date() + timedelta(days=day_offset)
        if time_part:
            parsed_time = _parse_time_component(time_part)
        else:
            parsed_time = time(DEFAULT_DUE_HOUR, DEFAULT_DUE_MINUTE)
            used_default_time = True
        dt_local = datetime.combine(expected_local_date, parsed_time, tzinfo=tz)

    # 2. ISO-8601 completo com timezone explícito (ex.: 2026-12-11T15:00:00Z ou -03:00)
    if dt_local is None and re.search(r"(?:[zZ]|[+-]\d{2}:\d{2})$", raw):
        iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        try:
            parsed_iso = datetime.fromisoformat(iso_candidate)
            if parsed_iso.tzinfo is not None:
                dt_local = parsed_iso.astimezone(tz)
                expected_local_date = dt_local.date()
        except ValueError:
            pass

    # 3. Datas explícitas com hora (sem timezone -> interpreta no fuso local)
    if dt_local is None:
        cleaned_for_strptime = re.sub(r"(?i)\s+(?:às|as)\s+", " ", raw)
        datetime_formats = (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d-%m-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M",
        )
        for fmt in datetime_formats:
            try:
                naive_dt = datetime.strptime(cleaned_for_strptime, fmt)
                dt_local = naive_dt.replace(tzinfo=tz)
                expected_local_date = dt_local.date()
                break
            except ValueError:
                continue

    # 4. Datas explícitas sem hora -> aplica horário padrão local (12:00)
    if dt_local is None:
        date_formats = (
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%d/%m/%Y",
            "%d-%m-%Y",
        )
        for fmt in date_formats:
            try:
                parsed_date = datetime.strptime(raw, fmt).date()
                expected_local_date = parsed_date
                used_default_time = True
                dt_local = datetime.combine(
                    parsed_date,
                    time(DEFAULT_DUE_HOUR, DEFAULT_DUE_MINUTE),
                    tzinfo=tz,
                )
                break
            except ValueError:
                continue

    if dt_local is None or expected_local_date is None:
        raise ValueError(
            f"Data de vencimento inválida: '{due_date}'. "
            "Use formatos como 'hoje', 'amanhã', 'YYYY-MM-DD', 'DD/MM/YYYY' "
            "ou inclua horário (ex.: '2026-12-11 18:00' ou '11/12/2026 18:00')."
        )

    dt_utc = dt_local.astimezone(timezone.utc)
    verified_local = dt_utc.astimezone(tz)
    if verified_local.date() != expected_local_date:
        raise ValueError(
            "Falha ao validar a data local após conversão para UTC. "
            "Informe a data novamente com formato explícito."
        )

    return {
        "due_utc_iso": dt_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "due_local_iso": verified_local.isoformat(),
        "due_local_display": verified_local.strftime("%d/%m/%Y %H:%M"),
        "due_local_date": verified_local.strftime("%Y-%m-%d"),
        "timezone": tz_name,
        "used_default_time": used_default_time,
    }


def format_card_due(raw_due: Any) -> dict[str, Optional[str]]:
    """Converte o campo `due` retornado pelo Trello para representação local e UTC."""
    if raw_due is None:
        return {"prazo_local": None, "prazo_data_local": None, "prazo_utc": None}

    tz = get_app_timezone()

    if isinstance(raw_due, datetime):
        dt = raw_due if raw_due.tzinfo is not None else raw_due.replace(tzinfo=timezone.utc)
    elif isinstance(raw_due, str):
        cleaned = raw_due.strip()
        if not cleaned or cleaned.lower() == "null":
            return {"prazo_local": None, "prazo_data_local": None, "prazo_utc": None}
        iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
        try:
            dt = datetime.fromisoformat(iso_candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return {"prazo_local": cleaned, "prazo_data_local": None, "prazo_utc": cleaned}
    else:
        return {"prazo_local": str(raw_due), "prazo_data_local": None, "prazo_utc": None}

    dt_utc = dt.astimezone(timezone.utc)
    dt_local = dt_utc.astimezone(tz)
    return {
        "prazo_local": dt_local.strftime("%d/%m/%Y %H:%M"),
        "prazo_data_local": dt_local.strftime("%Y-%m-%d"),
        "prazo_utc": dt_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    }


class TrelloService:
    """Serviço centralizado para comunicação segura com a API do Trello."""

    def __init__(
        self,
        client: Any = None,
        board_name: Optional[str] = None,
        list_mapping: Optional[dict[str, str]] = None,
    ) -> None:
        load_project_env()
        self._client = client
        self._board_name = (
            board_name.strip()
            if isinstance(board_name, str) and board_name.strip()
            else os.getenv("TRELLO_BOARD_NAME", "").strip() or DEFAULT_BOARD_NAME
        )
        self._list_mapping = list_mapping or {}

    @property
    def board_name(self) -> str:
        """Retorna o nome do quadro configurado."""
        return self._board_name

    def _get_client(self) -> Any:
        """Obtém ou instancia o TrelloClient validando credenciais."""
        if self._client is not None:
            return self._client

        load_project_env()
        api_key = os.getenv("TRELLO_API_KEY", "").strip()
        api_secret = os.getenv("TRELLO_API_SECRET", "").strip()
        token = os.getenv("TRELLO_TOKEN", "").strip()

        missing = [
            name
            for name, value in (
                ("TRELLO_API_KEY", api_key),
                ("TRELLO_API_SECRET", api_secret),
                ("TRELLO_TOKEN", token),
            )
            if not value
        ]
        if missing:
            raise TrelloConfigurationError(
                "Credenciais do Trello incompletas no ambiente. "
                f"Configure no arquivo .env: {', '.join(missing)}."
            )

        self._client = TrelloClient(
            api_key=api_key,
            api_secret=api_secret,
            token=token,
        )
        return self._client

    def _list_open_boards(self, client: Any) -> list[Any]:
        """Lista quadros abertos, com fallback para mocks sem parâmetro board_filter."""
        try:
            boards = client.list_boards(board_filter="open")
        except TypeError:
            boards = client.list_boards()
        return [b for b in boards if not getattr(b, "closed", False)]

    def _list_open_lists(self, board: Any) -> list[Any]:
        """Lista listas abertas de um quadro, com fallback para mocks sem list_filter."""
        try:
            lists = board.list_lists(list_filter="open")
        except TypeError:
            lists = board.list_lists()
        return [lst for lst in lists if not getattr(lst, "closed", False)]

    def _list_open_cards(self, trello_list: Any) -> list[Any]:
        """Lista cartões abertos de uma lista, com fallback para mocks sem card_filter."""
        try:
            cards = trello_list.list_cards(card_filter="open")
        except TypeError:
            cards = trello_list.list_cards()
        return [c for c in cards if not getattr(c, "closed", False)]

    def get_board(self) -> Any:
        """Localiza o quadro configurado sem escolher silenciosamente em caso de ambiguidade."""
        client = self._get_client()
        open_boards = self._list_open_boards(client)

        target_norm = normalize_text(self._board_name)
        matches = [b for b in open_boards if normalize_text(getattr(b, "name", "")) == target_norm]

        if len(matches) == 1:
            return matches[0]

        if len(matches) > 1:
            exact_case = [b for b in matches if getattr(b, "name", "").strip() == self._board_name]
            if len(exact_case) == 1:
                return exact_case[0]
            board_details = ", ".join(
                f"'{getattr(b, 'name', '')}' (ID: {getattr(b, 'id', 'desconhecido')})"
                for b in matches
            )
            raise TrelloAmbiguousBoardError(
                f"Foram encontrados {len(matches)} quadros abertos com o nome '{self._board_name}': "
                f"{board_details}. Renomeie o quadro duplicado no Trello ou ajuste TRELLO_BOARD_NAME "
                "para evitar alterações no quadro errado."
            )

        available = [getattr(b, "name", "") for b in open_boards if getattr(b, "name", "")]
        available_msg = (
            f" Quadros abertos disponíveis: {', '.join(available)}."
            if available
            else " Nenhum quadro aberto foi encontrado na conta."
        )
        raise TrelloBoardNotFoundError(
            f"Quadro '{self._board_name}' não encontrado no Trello.{available_msg} "
            "Verifique a variável TRELLO_BOARD_NAME no arquivo .env."
        )

    def _configured_list_name(self, canonical_status: str) -> Optional[str]:
        """Retorna nome customizado da lista via construtor ou variável de ambiente."""
        if canonical_status in self._list_mapping and self._list_mapping[canonical_status].strip():
            return self._list_mapping[canonical_status].strip()
        env_var = STATUS_ENV_OVERRIDES.get(canonical_status)
        if env_var:
            env_val = os.getenv(env_var, "").strip()
            if env_val:
                return env_val
        return None

    def resolve_list(self, canonical_status: str, board: Any = None) -> Any:
        """Encontra a lista aberta correspondente ao status canônico informado."""
        if canonical_status not in CANONICAL_STATUS_LABELS:
            raise ValueError(f"Status canônico inválido: '{canonical_status}'.")

        target_board = board or self.get_board()
        open_lists = self._list_open_lists(target_board)
        configured_name = self._configured_list_name(canonical_status)

        if configured_name:
            target_norm = normalize_text(configured_name)
            matches = [
                lst for lst in open_lists if normalize_text(getattr(lst, "name", "")) == target_norm
            ]
        else:
            accepted_names = set(LIST_NAME_ALIASES[canonical_status])
            matches = [
                lst for lst in open_lists if normalize_text(getattr(lst, "name", "")) in accepted_names
            ]

        if len(matches) == 1:
            return matches[0]

        env_hint = STATUS_ENV_OVERRIDES[canonical_status]
        label = CANONICAL_STATUS_LABELS[canonical_status]
        available_names = [getattr(lst, "name", "") for lst in open_lists]

        if len(matches) > 1:
            found_names = ", ".join(f"'{getattr(lst, 'name', '')}'" for lst in matches)
            raise TrelloAmbiguousListError(
                f"Mais de uma lista aberta corresponde ao status '{label}': {found_names}. "
                f"Defina {env_hint} no .env com o nome exato da lista desejada."
            )

        available_msg = (
            f" Listas abertas encontradas no quadro '{getattr(target_board, 'name', self._board_name)}': "
            f"{', '.join(available_names)}."
            if available_names
            else " O quadro não possui listas abertas."
        )
        raise TrelloListNotFoundError(
            f"Lista para o status '{label}' não encontrada.{available_msg} "
            f"Crie/renomeie a lista para '{label}' no Trello ou configure {env_hint} no arquivo .env."
        )

    def create_card(
        self,
        name: str,
        description: str = "",
        due_utc_iso: Optional[str] = None,
    ) -> dict[str, Any]:
        """Cria um novo cartão na lista 'A fazer' do quadro configurado."""
        board = self.get_board()
        todo_list = self.resolve_list("a_fazer", board=board)
        due_param = due_utc_iso if due_utc_iso else "null"

        card = todo_list.add_card(
            name=name,
            desc=description,
            due=due_param,
        )
        due_info = format_card_due(getattr(card, "due", due_utc_iso))
        return {
            "id": getattr(card, "id", None),
            "nome": getattr(card, "name", name),
            "descricao": getattr(card, "desc", description) or "",
            "status": getattr(todo_list, "name", CANONICAL_STATUS_LABELS["a_fazer"]),
            "prazo_local": due_info["prazo_local"],
            "prazo_data_local": due_info["prazo_data_local"],
            "prazo_utc": due_info["prazo_utc"],
        }

    def list_cards(self, canonical_status: str = "todas") -> list[dict[str, Any]]:
        """Lista cartões abertos do quadro, de todas as listas ou filtrados por status."""
        board = self.get_board()
        if canonical_status == "todas":
            target_lists = self._list_open_lists(board)
        else:
            target_lists = [self.resolve_list(canonical_status, board=board)]

        tasks: list[dict[str, Any]] = []
        for trello_list in target_lists:
            cards = self._list_open_cards(trello_list)
            for card in cards:
                due_info = format_card_due(getattr(card, "due", None))
                tasks.append(
                    {
                        "id": getattr(card, "id", ""),
                        "nome": getattr(card, "name", ""),
                        "descricao": getattr(card, "desc", "") or "",
                        "prazo_local": due_info["prazo_local"],
                        "prazo_data_local": due_info["prazo_data_local"],
                        "prazo_utc": due_info["prazo_utc"],
                        "status": getattr(trello_list, "name", ""),
                    }
                )
        return tasks

    def find_cards(
        self,
        identifier: str,
        board: Any = None,
    ) -> tuple[list[tuple[Any, Any]], list[dict[str, Any]]]:
        """Localiza cartões abertos por ID exato ou nome normalizado.

        Returns:
            Tupla (exact_matches, suggestions):
            - exact_matches: lista de pares (card, trello_list) que correspondem exatamente.
            - suggestions: lista de dicionários de cartões com correspondência parcial (quando não há exata).
        """
        target_board = board or self.get_board()
        open_lists = self._list_open_lists(target_board)
        raw_id = identifier.strip()
        norm_query = normalize_text(raw_id)

        all_cards: list[tuple[Any, Any]] = []
        for trello_list in open_lists:
            for card in self._list_open_cards(trello_list):
                all_cards.append((card, trello_list))

        # 1. Busca por ID exato (sem ambiguidade)
        id_matches = [
            (card, lst) for card, lst in all_cards if str(getattr(card, "id", "")).strip() == raw_id
        ]
        if id_matches:
            return id_matches, []

        # 2. Busca por nome exato normalizado (ignora caixa, acentos e espaços extras)
        name_matches = [
            (card, lst)
            for card, lst in all_cards
            if normalize_text(getattr(card, "name", "")) == norm_query
        ]
        if name_matches:
            return name_matches, []

        # 3. Sugestões parciais apenas informativas (nunca alteradas automaticamente)
        suggestions: list[dict[str, Any]] = []
        if norm_query:
            for card, lst in all_cards:
                card_norm = normalize_text(getattr(card, "name", ""))
                if norm_query in card_norm or card_norm in norm_query:
                    suggestions.append(self.serialize_card(card, lst))
        return [], suggestions

    @staticmethod
    def serialize_card(card: Any, trello_list: Any) -> dict[str, Any]:
        """Converte um par (card, lista) em dicionário padronizado."""
        due_info = format_card_due(getattr(card, "due", None))
        return {
            "id": getattr(card, "id", ""),
            "nome": getattr(card, "name", ""),
            "descricao": getattr(card, "desc", "") or "",
            "status": getattr(trello_list, "name", ""),
            "prazo_local": due_info["prazo_local"],
            "prazo_data_local": due_info["prazo_data_local"],
            "prazo_utc": due_info["prazo_utc"],
        }

    def move_card(self, card: Any, target_list: Any) -> None:
        """Move um cartão para a lista de destino."""
        card.change_list(target_list.id)

    def archive_card(self, card: Any) -> None:
        """Arquiva (fecha) um cartão no Trello sem excluí-lo permanentemente."""
        card.set_closed(True)
