"""Registro de uso das requisições (item 2 do estudo de caso): tempo, status e falhas das operações.

Middleware ASGI que grava um evento ``requisicao`` em ``eventos_uso`` para todo POST, PATCH e DELETE sob o
prefixo da API, exceto ``/auth/*``. Só metadados: molde da rota (nunca a URL com valores), status, duração,
usuário, projeto, entidade e, em ``detalhes``, o job criado, o código de erro e, nas rotas síncronas que chamam o
LLM, o modelo e as versões dos prompts. Nenhum corpo de requisição ou resposta é copiado.

O evento é gravado depois que a aplicação termina a requisição (resposta enviada, transação da requisição
fechada), numa conexão e transação próprias: assim não disputa o lock do SQLite com a transação da requisição, que
só faz commit depois de enviar a resposta. Em rotas com tarefa de background (jobs, uploads) a gravação espera a
tarefa; a data e a duração são as do fim da resposta. Uma falha ao gravar vira só um ``warning``.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.time import utc_now_iso
from app.llm.prompts import CODE_PROMPTS
from app.services import usage

logger = logging.getLogger(__name__)

RECORDED_METHODS = {"POST", "PATCH", "DELETE"}
MAX_BODY_BYTES = 64 * 1024  # só respostas pequenas são lidas (códigos de erro, jobs, id do projeto criado)

# Rotas síncronas que chamam o LLM → prompts usados (chaves de ``prompts.prompt_versions``). Moldes sem o prefixo.
LLM_ROUTE_PROMPTS: dict[tuple[str, str], tuple[str, ...]] = {
    ("POST", "/historias/{historia_id}/criterios/gerar"): (CODE_PROMPTS, "GERACAO_CRITERIOS_ACEITACAO"),
    ("POST", "/historias/{historia_id}/auditoria-evidencias"): (CODE_PROMPTS, "VALIDACAO_EVIDENCIAS"),
    ("POST", "/historias/{historia_id}/avaliar"): (CODE_PROMPTS, "AVALIACAO_QUS_CONJUNTO", "QUS_INDIVIDUAL"),
    ("POST", "/historias/{historia_id}/perguntas/gerar"): (CODE_PROMPTS,),
    # só a divisão da história chama o LLM (critérios de cada parte)
    ("POST", "/historias/{historia_id}/aplicar-reescrita"): (CODE_PROMPTS,),
}


def remember_user(request: Request, user: dict) -> None:
    """Chamado por ``get_current_user``: o middleware lê o usuário depois da resposta."""
    request.state.usage_user = {"id": user["id"], "nome": user["nome"]}


def remember_project(request: Request, project_id: int | None) -> None:
    """Chamado por ``require_project_access`` com o projeto do recurso da rota (evita consultar de novo)."""
    request.state.usage_project_id = project_id


class _Capture:
    """Status e (se pequeno e JSON) corpo da resposta, observados no ``send``."""

    def __init__(self) -> None:
        self.status: int | None = None
        self.json_body = False
        self.body = bytearray()
        self.finished_at: float | None = None
        self.finished_iso: str | None = None

    def observe(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in message.get("headers", [])}
            self.json_body = headers.get("content-type", "").startswith("application/json")
        elif message["type"] == "http.response.body":
            if self.json_body and len(self.body) <= MAX_BODY_BYTES:
                self.body += message.get("body", b"")
            if not message.get("more_body", False) and self.finished_at is None:
                self.finished_at, self.finished_iso = time.perf_counter(), utc_now_iso()

    def parsed(self) -> dict[str, Any]:
        if not self.json_body or not self.body or len(self.body) > MAX_BODY_BYTES:
            return {}
        try:
            data = json.loads(bytes(self.body))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


class UsageMiddleware:
    def __init__(self, app: ASGIApp, api_prefix: str) -> None:
        self.app = app
        self.prefix = api_prefix
        self.skipped = (f"{api_prefix}/auth/", f"{api_prefix}/health")

    def _tracked(self, scope: Scope) -> bool:
        path = scope.get("path", "")
        return (scope["type"] == "http" and scope.get("method") in RECORDED_METHODS
                and path.startswith(f"{self.prefix}/") and not path.startswith(self.skipped))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._tracked(scope):
            await self.app(scope, receive, send)
            return
        capture, started = _Capture(), time.perf_counter()

        async def observed_send(message: Message) -> None:
            capture.observe(message)
            await send(message)

        try:
            await self.app(scope, receive, observed_send)
        except Exception:
            capture.status = capture.status or 500
            await self._record(scope, capture, started)
            raise
        await self._record(scope, capture, started)

    async def _record(self, scope: Scope, capture: _Capture, started: float) -> None:
        try:
            event = self._event(scope, capture, started)
            if event is not None:
                await run_in_threadpool(_save, scope["app"].state.container, event)
        except Exception as exc:  # o registro nunca derruba a operação
            logger.warning("Falha ao registrar o uso da requisição: %s", type(exc).__name__)

    def _event(self, scope: Scope, capture: _Capture, started: float) -> dict[str, Any] | None:
        template = getattr(scope.get("route"), "path", None)
        if not template:
            return None  # rota inexistente (404/405 do roteador): não é uma operação da ferramenta
        if not template.startswith(f"{self.prefix}/"):
            template = f"{self.prefix}{template}"  # conforme a versão do FastAPI, o molde vem sem o prefixo
        state = scope.get("state") or {}
        user = state.get("usage_user") or {}
        method, status = scope["method"], capture.status or 500
        params = scope.get("path_params") or {}
        entity, entity_id = next(iter(params.items()), (None, None))
        body = capture.parsed() if (status >= 400 or status == 202 or "usage_project_id" not in state) else {}
        ended = capture.finished_at or time.perf_counter()
        return {
            "usuario_id": user.get("id"), "responsavel": user.get("nome"),
            "projeto_id": state.get("usage_project_id") or _returned_project(template, self.prefix, body, status),
            "entidade": entity.removesuffix("_id") if entity else None, "entidade_id": entity_id,
            "metodo": method, "rota": template, "status_http": status,
            "duracao_ms": int(round((ended - started) * 1000)),
            "detalhes": self._details(method, template, status, body, scope),
            "criado_em": capture.finished_iso or utc_now_iso(),
        }

    def _details(self, method: str, template: str, status: int, body: dict, scope: Scope) -> dict[str, Any]:
        details: dict[str, Any] = {}
        if status == 202 and "/jobs/" in str(body.get("url_status", "")):
            details["job_id"] = body.get("id")
        if status >= 400:
            error = body.get("erro")
            details["codigo"] = error.get("codigo") if isinstance(error, dict) else None
        prompt_keys = LLM_ROUTE_PROMPTS.get((method, template.removeprefix(self.prefix)))
        if prompt_keys:
            details.update(usage.llm_metadata(scope["app"].state.container.llm, prompt_keys))
        return details


def _returned_project(template: str, prefix: str, body: dict, status: int) -> int | None:
    """Sem projeto na rota (ex.: ``POST /projetos``): o id devolvido na resposta, se houver."""
    if status >= 300:
        return None
    if isinstance(body.get("projeto_id"), int):
        return body["projeto_id"]
    if template == f"{prefix}/projetos" and isinstance(body.get("id"), int):
        return body["id"]
    return None


def _save(container: Any, event: dict[str, Any]) -> None:
    with container.uow() as uow:
        usage.record(uow, usage.REQUEST, **event)
