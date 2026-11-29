"""Repositórios de usuários, sessões de login e códigos de verificação."""

from __future__ import annotations

from typing import Any

from app.repositories.base import BaseRepository


class UserRepository(BaseRepository):
    table = "usuarios"

    def get_by_email(self, email: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM usuarios WHERE email = ?", (email,)).fetchone()
        return self._decode(row)


class SessionRepository(BaseRepository):
    table = "sessoes"

    def get_active_by_hash(self, token_hash: str, now: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM sessoes WHERE token_hash = ? AND revogada_em IS NULL AND expira_em > ?",
            (token_hash, now),
        ).fetchone()
        return self._decode(row)

    def revoke(self, session_id: int, now: str) -> None:
        self.conn.execute("UPDATE sessoes SET revogada_em = ? WHERE id = ? AND revogada_em IS NULL", (now, session_id))

    def revoke_all_for_user(self, user_id: int, now: str) -> None:
        """Encerra todas as sessões do usuário (ex.: depois de trocar a senha)."""
        self.conn.execute(
            "UPDATE sessoes SET revogada_em = ? WHERE usuario_id = ? AND revogada_em IS NULL", (now, user_id)
        )


class VerificationCodeRepository(BaseRepository):
    """Códigos de uso único por e-mail (recuperação de senha e autenticação por código)."""

    table = "codigos_verificacao"

    def latest_valid(self, user_id: int, purpose: str, now: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM codigos_verificacao WHERE usuario_id = ? AND finalidade = ? AND usado_em IS NULL "
            "AND expira_em > ? ORDER BY id DESC LIMIT 1",
            (user_id, purpose, now),
        ).fetchone()
        return self._decode(row)
