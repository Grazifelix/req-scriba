"""Casos de uso de contas: cadastro, login, logout e validação da sessão.

O login confere e-mail e senha e só então abre a sessão (``_open_session``). A autenticação por código enviado
por e-mail entra entre essas duas etapas, usando ``codigos_verificacao``; a recuperação de senha usa a mesma
tabela e, ao trocar a senha, ``uow.sessions.revoke_all_for_user`` encerra as sessões abertas.
"""

from __future__ import annotations

import logging

from app.core import security
from app.core.errors import AuthenticationError, ConflictError
from app.core.time import utc_iso_after, utc_now_iso
from app.db.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)

INVALID_CREDENTIALS = "E-mail ou senha inválidos."
INVALID_SESSION = "Sessão ausente, expirada ou encerrada. Entre novamente."


def normalize_email(email: str) -> str:
    return email.strip().lower()


def present_user(user: dict) -> dict:
    return {"id": user["id"], "nome": user["nome"], "email": user["email"], "criado_em": user["criado_em"]}


class AuthService:
    def __init__(self, uow: UnitOfWork, session_hours: int) -> None:
        self.uow = uow
        self.session_hours = session_hours

    def create_user(self, nome: str, email: str, senha: str) -> dict:
        """Cria a conta (sem abrir sessão). E-mail já usado → 409."""
        email = normalize_email(email)
        if self.uow.users.get_by_email(email):
            raise ConflictError("Já existe uma conta com este e-mail.", {"campo": "email"})
        now = utc_now_iso()
        user_id = self.uow.users.insert({
            "nome": nome.strip(), "email": email, "senha_hash": security.hash_password(senha),
            "criado_em": now, "atualizado_em": now,
        })
        logger.info("Usuário %d criado.", user_id)
        return self.uow.users.get(user_id)

    def register(self, nome: str, email: str, senha: str) -> dict:
        """Cadastro com login automático."""
        return self._open_session(self.create_user(nome, email, senha))

    def login(self, email: str, senha: str) -> dict:
        user = self.uow.users.get_by_email(normalize_email(email))
        # A mesma mensagem para e-mail inexistente, senha errada ou conta inativa: não revela quais e-mails existem.
        if not user or not security.verify_password(senha, user["senha_hash"]) or not user["ativo"]:
            raise AuthenticationError(INVALID_CREDENTIALS)
        return self._open_session(user)

    def authenticate(self, token: str) -> tuple[dict, dict]:
        """Usuário e sessão do token; 401 se a sessão não vale mais ou a conta foi desativada."""
        session = self.uow.sessions.get_active_by_hash(security.hash_token(token), utc_now_iso())
        user = self.uow.users.get(session["usuario_id"]) if session else None
        if not user or not user["ativo"]:
            raise AuthenticationError(INVALID_SESSION)
        return user, session

    def logout(self, session_id: int) -> None:
        self.uow.sessions.revoke(session_id, utc_now_iso())

    def _open_session(self, user: dict) -> dict:
        token = security.new_token()
        expires = utc_iso_after(self.session_hours)
        self.uow.sessions.insert({
            "usuario_id": user["id"], "token_hash": security.hash_token(token),
            "criado_em": utc_now_iso(), "expira_em": expires,
        })
        return {"token": token, "tipo": "bearer", "expira_em": expires, "usuario": present_user(user)}
