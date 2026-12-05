"""Dependências injetadas nos routers: container, transação, usuário logado e acesso por dono do projeto."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.usage import remember_project, remember_user
from app.core.container import Container
from app.core.errors import AuthenticationError, NotFoundError
from app.db.unit_of_work import UnitOfWork
from app.repositories.projects import RESOURCE_PROJECT_QUERIES
from app.services.auth import INVALID_SESSION, AuthService

# O `<audio src>` do navegador não envia cabeçalhos: só esta rota aceita o token na query (`?token=`).
# Comparado com o molde da rota (com ou sem o prefixo /api/v1, conforme a versão do FastAPI).
QUERY_TOKEN_ROUTE = "/audios/{audio_id}/arquivo"

bearer = HTTPBearer(auto_error=False, description="Token devolvido por `POST /auth/login` ou `/auth/cadastro`.")


@dataclass(frozen=True)
class CurrentUser:
    user: dict
    session_id: int

    @property
    def id(self) -> int:
        return self.user["id"]


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_uow(container: Container = Depends(get_container)) -> Iterator[UnitOfWork]:
    """Uma transação por requisição: commit no sucesso, rollback em erro."""
    uow = container.uow()
    try:
        yield uow
        uow.commit()
    except Exception:
        uow.rollback()
        raise
    finally:
        uow.close()


def get_auth_service(uow: UnitOfWork = Depends(get_uow), container: Container = Depends(get_container)) -> AuthService:
    return AuthService(uow, container.settings.session_hours)


def _token(request: Request, credentials: HTTPAuthorizationCredentials | None) -> str | None:
    if credentials and credentials.scheme.lower() == "bearer":
        return credentials.credentials
    route = request.scope.get("route")
    if route is not None and str(getattr(route, "path", "")).endswith(QUERY_TOKEN_ROUTE):
        return request.query_params.get("token")
    return None


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    service: AuthService = Depends(get_auth_service),
) -> CurrentUser:
    token = _token(request, credentials)
    if not token:
        raise AuthenticationError(INVALID_SESSION)
    user, session = service.authenticate(token)
    remember_user(request, user)
    return CurrentUser(user=user, session_id=session["id"])


def get_actor(current: CurrentUser = Depends(get_current_user)) -> str:
    """Responsável pelas alterações (versões, decisões, respostas): o nome do usuário logado."""
    return current.user["nome"]


def require_project_access(
    request: Request, current: CurrentUser = Depends(get_current_user), uow: UnitOfWork = Depends(get_uow),
) -> CurrentUser:
    """Recurso de projeto de outro usuário responde 404, como se não existisse.

    O primeiro parâmetro de rota conhecido identifica o projeto; ids aninhados (segmento, item, critério) são
    conferidos contra o recurso pai pelos serviços. Recurso inexistente segue para o serviço, que responde 404.
    """
    for param, value in request.path_params.items():
        if param not in RESOURCE_PROJECT_QUERIES:
            continue
        project_id, owner = uow.projects.project_of_resource(param, value)
        if project_id is not None and owner != current.id:
            raise NotFoundError("Recurso não encontrado.", {"recurso": param.removesuffix("_id"), "id": value})
        if project_id is not None:
            remember_project(request, project_id)  # para o registro de uso (app/api/usage.py)
        break
    return current
