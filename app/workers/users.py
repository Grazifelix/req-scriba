"""Cria uma conta pelo terminal (`make user`), para incluir testadores sem passar pelo cadastro.

    python -m app.workers.users --nome "Ana Souza" --email ana@exemplo.com [--senha-stdin] [--atribuir-projetos-sem-dono]

Sem ``--senha-stdin``, a senha é pedida sem eco no terminal. A senha nunca vai para argumentos nem para o log.
``--atribuir-projetos-sem-dono`` passa à conta os projetos criados antes do login (coluna ``usuario_id`` vazia).
Só abre o SQLite (não precisa do LLM nem do ChromaDB) e pode rodar com a API no ar.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import sys

from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.db.database import Database
from app.db.unit_of_work import UnitOfWork
from app.schemas.auth import RegisterIn
from app.services.auth import AuthService

logger = logging.getLogger(__name__)


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cria uma conta de acesso ao ReqScriba.")
    parser.add_argument("--nome", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--senha-stdin", action="store_true", help="lê a senha da primeira linha da entrada padrão")
    parser.add_argument("--atribuir-projetos-sem-dono", action="store_true",
                        help="passa à conta os projetos que ainda não têm dono")
    return parser.parse_args(argv)


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Senha: ")
    if password != getpass.getpass("Repita a senha: "):
        raise ValueError("As senhas não conferem.")
    return password


def create_user(settings: Settings, nome: str, email: str, senha: str, assign_orphans: bool) -> tuple[dict, int]:
    """Valida como no cadastro da API, cria a conta e, se pedido, atribui os projetos sem dono."""
    data = RegisterIn(nome=nome, email=email, senha=senha)
    settings.ensure_dirs()
    database = Database(settings.db_path)
    database.initialize()
    with UnitOfWork(database) as uow:
        user = AuthService(uow, settings.session_hours).create_user(data.nome, data.email, data.senha)
        assigned = uow.projects.assign_orphans(user["id"]) if assign_orphans else 0
    return user, assigned


def main(argv: list[str] | None = None) -> int:
    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = _parse(argv)
    try:
        password = _read_password(args.senha_stdin)
        user, assigned = create_user(settings, args.nome, args.email, password, args.atribuir_projetos_sem_dono)
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in err["loc"]) for err in exc.errors())
        logger.error("Dados inválidos: %s (senha: 8 a 128 caracteres).", fields)
        return 1
    except (AppError, ValueError) as exc:
        logger.error("Conta não criada: %s", getattr(exc, "message", str(exc)))
        return 1
    logger.info("Conta %d criada para %s. Projetos atribuídos: %d.", user["id"], user["email"], assigned)
    return 0


if __name__ == "__main__":
    sys.exit(main())
