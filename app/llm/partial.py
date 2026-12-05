"""Leitura incremental de uma resposta JSON em streaming: devolve cada objeto completo de certas listas (ex.: cada
história de "historias", cada item de "analise.funcionalidades") assim que ele termina de chegar, antes do fim da
resposta.

Funciona com JSON compacto ou indentado e ignora texto antes do primeiro "{" (ex.: cerca de markdown).
Objeto que não for JSON válido é ignorado: a resposta completa continua sendo validada pelo parsing normal.
"""

from __future__ import annotations

import json
from typing import Any, Iterable


class PartialListReader:
    """``feed(trecho)`` devolve ``(lista, objeto)`` de cada objeto das listas ``keys`` que ficou completo com aquele
    trecho. ``parent``: caminho de chaves de objeto até as listas (``()`` = raiz; ``("analise",)`` = dentro de
    "analise")."""

    def __init__(self, keys: Iterable[str], parent: tuple[str, ...] = ()) -> None:
        self.keys = set(keys)
        self.parent = parent
        self.reset()

    def reset(self) -> None:
        self._text = ""
        # Pilha de contêineres abertos: (caractere, chave no objeto pai, lista alvo?)
        self._stack: list[tuple[str, str | None, bool]] = []
        self._in_string = False
        self._escape = False
        self._string_start = -1
        self._last_string: str | None = None
        self._pending_key: str | None = None  # chave lida antes de ":" no objeto do topo
        self._object_start = -1
        self._object_list: str | None = None

    def feed(self, chunk: str) -> list[tuple[str, dict[str, Any]]]:
        start = len(self._text)
        self._text += chunk
        found: list[tuple[str, dict[str, Any]]] = []
        for i in range(start, len(self._text)):
            item = self._step(self._text, i)
            if item is not None:
                found.append(item)
        return found

    def _step(self, text: str, i: int) -> tuple[str, dict[str, Any]] | None:
        char = text[i]
        if self._in_string:
            if self._escape:
                self._escape = False
            elif char == "\\":
                self._escape = True
            elif char == '"':
                self._in_string = False
                self._last_string = text[self._string_start + 1:i]
            return None
        if char == '"':
            self._in_string, self._string_start = True, i
        elif char == ":" and self._stack and self._stack[-1][0] == "{":
            self._pending_key = self._last_string
        elif char == ",":
            self._pending_key = None
        elif char in "{[":
            self._open(char, i)
        elif char in "}]":
            return self._close(text, i)
        return None

    def _is_target_list(self) -> bool:
        """A lista prestes a abrir fica nas chaves alvo, dentro do caminho ``parent`` (só objetos até ela)."""
        if self._pending_key not in self.keys or not self._stack:
            return False
        if any(char != "{" for char, _, _ in self._stack):
            return False
        return tuple(key for _, key, _ in self._stack[1:]) == self.parent

    def _open(self, char: str, i: int) -> None:
        top = self._stack[-1] if self._stack else None
        key = self._pending_key if top and top[0] == "{" else None
        target = char == "[" and self._is_target_list()
        if char == "{" and top and top[2]:  # objeto direto de uma lista alvo
            self._object_start, self._object_list = i, top[1]
        self._stack.append((char, key, target))
        self._pending_key = None

    def _close(self, text: str, i: int) -> tuple[str, dict[str, Any]] | None:
        if not self._stack:
            return None
        char, _, _ = self._stack.pop()
        top = self._stack[-1] if self._stack else None
        if char != "{" or not (top and top[2]) or self._object_start < 0:
            return None
        start, list_key = self._object_start, self._object_list
        self._object_start, self._object_list = -1, None
        try:
            item = json.loads(text[start:i + 1])
        except ValueError:
            return None
        return (list_key, item) if isinstance(item, dict) and list_key else None
