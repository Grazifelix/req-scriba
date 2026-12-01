"""Schemas de cadastro, login e sessão."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from app.schemas.common import InputModel, OutputModel

# Validação simples (sem dependência nova): algo@dominio.tld, sem espaços. A confirmação real do endereço virá
# com a verificação por código enviado por e-mail.
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=254,
                                         pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# Senha não é aparada: espaços fazem parte dela.
NewPassword = Annotated[str, StringConstraints(min_length=8, max_length=128)]
Password = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class RegisterIn(InputModel):
    nome: Name = Field(examples=["Ana Souza"])
    email: Email = Field(examples=["ana@exemplo.com"])
    senha: NewPassword = Field(description="De 8 a 128 caracteres")


class LoginIn(InputModel):
    email: Email = Field(examples=["ana@exemplo.com"])
    senha: Password


class UserOut(OutputModel):
    id: int
    nome: str
    email: str
    criado_em: str


class SessionOut(OutputModel):
    token: str = Field(description="Envie como `Authorization: Bearer <token>`")
    tipo: str = Field(description="Sempre `bearer`")
    expira_em: str
    usuario: UserOut
