"""Leitura incremental de uma resposta JSON em streaming: devolve cada objeto completo de uma lista do nível
de cima (ex.: cada história de "historias") assim que ele termina de chegar, antes do fim da resposta.

Funciona com JSON compacto ou indentado e ignora texto antes do primeiro "{" (ex.: cerca de markdown).
Objeto que não for JSON válido é ignorado: a resposta completa continua sendo validada pelo parsing normal.
"""

from __future__ import annotations

import json
from typing import Any


class PartialListReader:
    """``feed(trecho)`` devolve os objetos de ``key`` que ficaram completos com aquele trecho."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.reset()

    def reset(self) -> None:
        self._text = ""
        self._stack: list[str] = []
        self._in_string = False
        self._escape = False
        self._string_start = -1
        self._last_string: str | None = None
        self._current_key: str | None = None
        self._list_depth: int | None = None  # profundidade da pilha dentro da lista alvo
        self._object_start = -1

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        start = len(self._text)
        self._text += chunk
        found: list[dict[str, Any]] = []
        for i in range(start, len(self._text)):
            item = self._step(self._text, i)
            if item is not None:
                found.append(item)
        return found

    def _step(self, text: str, i: int) -> dict[str, Any] | None:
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
        elif char == ":" and len(self._stack) == 1:
            self._current_key = self._last_string
        elif char in "{[":
            self._open(char, i)
        elif char in "}]":
            return self._close(text, i)
        return None

    def _open(self, char: str, i: int) -> None:
        if char == "[" and self._stack == ["{"] and self._current_key == self.key and self._list_depth is None:
            self._list_depth = 2
        elif char == "{" and self._list_depth is not None and len(self._stack) == self._list_depth:
            self._object_start = i
        self._stack.append(char)

    def _close(self, text: str, i: int) -> dict[str, Any] | None:
        if not self._stack:
            return None
        self._stack.pop()
        if self._list_depth is not None and len(self._stack) < self._list_depth:
            self._list_depth = None  # a lista alvo terminou
            return None
        if text[i] == "}" and self._object_start >= 0 and len(self._stack) == self._list_depth:
            start, self._object_start = self._object_start, -1
            try:
                item = json.loads(text[start:i + 1])
            except ValueError:
                return None
            return item if isinstance(item, dict) else None
        return None
