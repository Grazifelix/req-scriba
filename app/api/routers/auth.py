"""Rotas de cadastro, login e sessão (públicas, exceto `me` e `logout`)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import CurrentUser, get_auth_service, get_current_user
from app.schemas.auth import LoginIn, RegisterIn, SessionOut, UserOut
from app.schemas.common import ERROR_RESPONSES
from app.services.auth import AuthService, present_user

router = APIRouter(prefix="/auth", tags=["Autenticação"], responses=ERROR_RESPONSES)


@router.post("/cadastro", response_model=SessionOut, status_code=status.HTTP_201_CREATED, summary="Criar conta",
             description="Cria a conta e já abre a sessão. E-mail já cadastrado responde `409`.")
def register(body: RegisterIn, service: AuthService = Depends(get_auth_service)):
    return service.register(body.nome, body.email, body.senha)


@router.post("/login", response_model=SessionOut, summary="Entrar",
             description="Confere e-mail e senha e devolve o token da sessão. Credenciais inválidas: `401`.")
def login(body: LoginIn, service: AuthService = Depends(get_auth_service)):
    return service.login(body.email, body.senha)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Sair",
             description="Encerra a sessão do token enviado.")
def logout(current: CurrentUser = Depends(get_current_user), service: AuthService = Depends(get_auth_service)):
    service.logout(current.session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut, summary="Usuário da sessão")
def me(current: CurrentUser = Depends(get_current_user)):
    return present_user(current.user)
