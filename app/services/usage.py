"""Registro de uso para o estudo de caso (``eventos_uso``).

Regra: nenhum conteúdo (texto de HU, critério, trecho, transcrição, nome de arquivo ou motivo livre) entra
num evento; só ids, tipos, status, contagens, durações, rotas e versões (``docs/security.md`` §5).
"""

from __future__ import annotations

from typing import Any

from app.core.time import utc_now_iso
from app.db.unit_of_work import UnitOfWork

REQUEST = "requisicao"
STORY_STATUS = "historia_status"
DELETION = "exclusao"


def record(uow: UnitOfWork, kind: str, *, detalhes: dict[str, Any] | None = None, criado_em: str | None = None,
           **fields: Any) -> int:
    """Grava um evento na transação de ``uow`` (quem chama decide o commit). ``fields``: colunas de ``eventos_uso``.
    ``criado_em``: só quando o momento do evento é anterior à gravação (requisições); padrão: agora."""
    values = {k: v for k, v in fields.items() if v is not None}
    if "entidade_id" in values:
        values["entidade_id"] = str(values["entidade_id"])
    return uow.usage_events.insert({**values, "tipo": kind, "detalhes": detalhes or {},
                                    "criado_em": criado_em or utc_now_iso()})
