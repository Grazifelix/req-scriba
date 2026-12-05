"""Repositório de projetos (inclui agregações para os campos derivados)."""

from __future__ import annotations

from typing import Any

from app.repositories.base import BaseRepository


# Parâmetro de rota -> consulta que devolve o projeto do recurso (base do controle de acesso por dono)
RESOURCE_PROJECT_QUERIES = {
    "projeto_id": "SELECT id FROM projetos WHERE id = ?",
    "historia_id": "SELECT projeto_id FROM historias WHERE id = ?",
    "audio_id": "SELECT projeto_id FROM audios WHERE id = ?",
    "documento_id": "SELECT projeto_id FROM documentos WHERE id = ?",
    "analise_id": "SELECT projeto_id FROM analises WHERE id = ?",
    "pergunta_id": "SELECT projeto_id FROM perguntas_followup WHERE id = ?",
    "sugestao_id": "SELECT projeto_id FROM sugestoes_atualizacao WHERE id = ?",
    "trecho_id": "SELECT projeto_id FROM trechos_fonte WHERE id = ?",
    "job_id": "SELECT projeto_id FROM jobs WHERE id = ?",
    "auditoria_id": "SELECT h.projeto_id FROM auditorias_evidencia a JOIN historias h ON h.id = a.historia_id "
                    "WHERE a.id = ?",
}


class ProjectRepository(BaseRepository):
    table = "projetos"

    def list_by_owner(self, user_id: int) -> list[dict[str, Any]]:
        return self._select("usuario_id = ?", (user_id,), order="id DESC")

    def assign_orphans(self, user_id: int) -> int:
        """Passa ao usuário os projetos sem dono (criados antes do login). Devolve quantos foram atribuídos."""
        cur = self.conn.execute("UPDATE projetos SET usuario_id = ? WHERE usuario_id IS NULL", (user_id,))
        return cur.rowcount

    def project_of_resource(self, param: str, value: Any) -> tuple[int | None, int | None]:
        """Projeto e dono do projeto ao qual pertence o recurso identificado pelo parâmetro de rota ``param``.

        Devolve ``(projeto_id, usuario_id)``; ``projeto_id`` é None quando o recurso não existe.
        """
        row = self.conn.execute(
            f"SELECT p.id, p.usuario_id FROM projetos p WHERE p.id = ({RESOURCE_PROJECT_QUERIES[param]})", (value,)
        ).fetchone()
        return (row[0], row[1]) if row else (None, None)

    def counts(self, project_id: int) -> dict[str, int]:
        row = self.conn.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM audios WHERE projeto_id = :p) AS total_audios,
              (SELECT COUNT(*) FROM documentos WHERE projeto_id = :p) AS total_documentos,
              (SELECT COUNT(*) FROM historias WHERE projeto_id = :p AND status = 'aprovada')
                  AS total_historias_prontas,
              (SELECT COUNT(*) FROM historias WHERE projeto_id = :p
                  AND status IN ('em_revisao', 'falta_informacao')) AS total_historias_pendentes,
              (SELECT COUNT(*) FROM historias WHERE projeto_id = :p AND status = 'desaprovada')
                  AS total_historias_desaprovadas
            """,
            {"p": project_id},
        ).fetchone()
        return dict(row)
