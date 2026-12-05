"""Contrato dos provedores de LLM e utilitários comuns aos adaptadores HTTP."""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterator, Protocol
from urllib.parse import urlparse

import requests

from app.core.errors import ExternalServiceError
from app.llm.parsing import extract_json

logger = logging.getLogger(__name__)

STRICT_JSON_REMINDER = (
    "Sua resposta anterior não era um JSON válido. Responda novamente APENAS com um objeto JSON "
    "válido, sem texto antes ou depois."
)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

Schema = dict[str, Any]


class StreamListener(Protocol):
    """Recebe a resposta enquanto o modelo a escreve. ``reset`` é chamado antes de cada tentativa (a
    retentativa por JSON inválido recomeça a resposta); ``feed`` recebe cada trecho novo do texto."""

    def reset(self) -> None: ...

    def feed(self, chunk: str) -> None: ...


ChatFunction = Callable[[list[dict[str, str]], "Schema | None", "StreamListener | None"], str]


class LLMClient(Protocol):
    def generate_json(
        self, system: str, prompt: str, schema: Schema | None = None, listener: StreamListener | None = None
    ) -> dict[str, Any]:
        """``schema``: JSON Schema da resposta. O adaptador só o envia ao provedor quando a saída estruturada
        está ligada (``REQSCRIBA_LLM_STRUCTURED_OUTPUT``); senão pede apenas JSON. A resposta é sempre
        normalizada pelo código, com ou sem schema.
        ``listener``: com ele, o adaptador pede a resposta em streaming e repassa cada trecho (prévia); o
        retorno é o mesmo. Sem ele, a chamada não usa streaming."""
        ...

    def health(self) -> dict[str, Any]: ...


def generate_json_with_retry(
    chat: ChatFunction, system: str, prompt: str, schema: Schema | None = None,
    listener: StreamListener | None = None,
) -> dict[str, Any]:
    """Envia o prompt e devolve o objeto JSON da resposta (1 retentativa se inválido)."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    if listener:
        listener.reset()
    content = chat(messages, schema, listener)
    parsed = extract_json(content)
    if parsed is not None:
        return parsed
    logger.warning("LLM retornou JSON inválido; nova tentativa com instrução estrita")
    messages += [{"role": "assistant", "content": content}, {"role": "user", "content": STRICT_JSON_REMINDER}]
    if listener:
        listener.reset()
    parsed = extract_json(chat(messages, schema, listener))
    if parsed is None:
        raise ExternalServiceError("O modelo de linguagem não retornou um JSON válido após nova tentativa.")
    return parsed


def post_json(
    session: requests.Session,
    url: str,
    payload: dict[str, Any],
    timeout: int,
    provider: str,
    secret: str | None = None,
) -> dict[str, Any]:
    """POST JSON que converte falhas em ExternalServiceError, sem expor `secret` nos detalhes."""
    return request_json(session, url, timeout, provider, secret, json=payload)


def stream_lines(
    session: requests.Session,
    url: str,
    payload: dict[str, Any],
    timeout: int,
    provider: str,
    secret: str | None = None,
) -> Iterator[str]:
    """POST com resposta em streaming: devolve as linhas não vazias, com o tratamento de erros de `post_json`.

    O ``timeout`` vale entre um trecho e o seguinte (não para a resposta inteira): uma geração longa não
    expira enquanto o modelo continua escrevendo."""
    try:
        response = session.post(url, timeout=timeout, json=payload, stream=True)
    except requests.Timeout as exc:
        raise ExternalServiceError(f"Tempo esgotado ao chamar {provider} ({url}).") from exc
    except requests.RequestException as exc:
        raise ExternalServiceError(
            f"Não foi possível conectar a {provider} ({url}). Verifique se o serviço está em execução."
        ) from exc
    with response:
        if response.status_code >= 400:
            detail = response.text
            if secret:
                detail = detail.replace(secret, "***")
            raise ExternalServiceError(
                f"{provider} respondeu com erro HTTP {response.status_code}.", {"resposta": detail[:300]}
            )
        try:
            # Linhas em bytes, decodificadas aqui: o servidor pode não declarar charset (ex.: NDJSON do Ollama).
            for line in response.iter_lines():
                if line:
                    yield line.decode("utf-8")
        except requests.Timeout as exc:
            raise ExternalServiceError(f"Tempo esgotado ao receber a resposta de {provider} ({url}).") from exc
        except requests.RequestException as exc:
            raise ExternalServiceError(f"A conexão com {provider} caiu durante a resposta ({url}).") from exc


def request_json(
    session: requests.Session,
    url: str,
    timeout: int,
    provider: str,
    secret: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """POST com corpo livre (`json=`, `data=`/`files=`) e resposta JSON, com o tratamento de `post_json`."""
    try:
        response = session.post(url, timeout=timeout, **kwargs)
    except requests.Timeout as exc:
        raise ExternalServiceError(f"Tempo esgotado ao chamar {provider} ({url}).") from exc
    except requests.RequestException as exc:
        raise ExternalServiceError(
            f"Não foi possível conectar a {provider} ({url}). Verifique se o serviço está em execução."
        ) from exc
    if response.status_code >= 400:
        detail = response.text
        if secret:
            detail = detail.replace(secret, "***")
        raise ExternalServiceError(
            f"{provider} respondeu com erro HTTP {response.status_code}.", {"resposta": detail[:300]}
        )
    try:
        return response.json()
    except ValueError as exc:
        raise ExternalServiceError(f"Resposta de {provider} não é JSON.") from exc


def check_model(
    provider: str,
    model: str,
    list_models: Callable[[], list[str]],
    matches: Callable[[str, str], bool] = str.__eq__,
) -> dict[str, Any]:
    """Saúde de um modelo: o provedor responde e o modelo está na lista de `list_models`."""
    result: dict[str, Any] = {"provedor": provider, "modelo": model}
    try:
        models = list_models()
    except (requests.RequestException, ValueError, AttributeError, TypeError) as exc:
        return {**result, "status": "indisponivel", "detalhe": str(exc)[:200]}
    missing = [] if any(matches(listed, model) for listed in models) else [model]
    return {**result, "status": "modelos_ausentes" if missing else "ok", "modelos_ausentes": missing}


def is_local_url(url: str) -> bool:
    return urlparse(url).hostname in LOCAL_HOSTS
