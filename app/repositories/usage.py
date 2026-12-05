"""Repositório do registro de uso (``eventos_uso``): só ids, tipos, rotas, status e durações, nunca conteúdo."""

from __future__ import annotations

from typing import Any

from app.repositories.base import BaseRepository


class UsageEventRepository(BaseRepository):
    table = "eventos_uso"
    json_columns = ("detalhes",)

    def list_by_project(self, project_id: int, kind: str | None = None) -> list[dict[str, Any]]:
        if kind:
            return self._select("projeto_id = ? AND tipo = ?", (project_id, kind))
        return self._select("projeto_id = ?", (project_id,))
