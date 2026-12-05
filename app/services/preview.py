"""Progresso visível de um job em andamento: etapas e prévia das histórias enquanto o LLM as escreve.

A prévia é só leitura e provisória: as histórias ainda passam por deduplicação, descarte das já existentes,
lacunas de conjunto e validação antes de serem gravadas. Ela fica em ``resultado.previa`` enquanto o job roda
e sai do resultado quando o job termina (as histórias gravadas a substituem).
"""

from __future__ import annotations

from typing import Any

from app.core.container import Container
from app.core.time import utc_now_iso
from app.llm.parsing import normalize_story
from app.llm.partial import PartialListReader
from app.services.stories import build_content


def preview_item(raw: dict[str, Any], batch: int) -> dict[str, Any] | None:
    """Título e texto da HU como os da história gravada: a mesma normalização da resposta final
    (``normalize_story``) e o mesmo texto (``build_content``: "Como …, quero …, para …." com "[A DEFINIR: …]" no
    que falta). Sem funcionalidade, a história é descartada, como no parsing."""
    story = normalize_story(raw, set())
    if story is None:
        return None
    content = build_content(story)
    return {"lote": batch, "titulo": content["titulo"], "historia": content["historia"]}


class JobProgress:
    """Grava ``resultado.etapas`` e ``resultado.previa`` juntos: um não apaga o outro."""

    def __init__(self, container: Container, job_id: str) -> None:
        self.container = container
        self.job_id = job_id
        self.stages: list[dict[str, Any]] = []
        self.preview: list[dict[str, Any]] = []

    def set_stages(self, stages: list[dict[str, Any]]) -> None:
        self.stages = stages
        self._write()

    def add_preview(self, items: list[dict[str, Any]]) -> None:
        self.preview.extend(items)
        self._write()

    def drop_batch(self, batch: int) -> None:
        """Retentativa do lote (JSON inválido): a resposta recomeça, e a prévia dele também."""
        kept = [item for item in self.preview if item["lote"] != batch]
        if len(kept) != len(self.preview):
            self.preview = kept
            self._write()

    def _write(self) -> None:
        result: dict[str, Any] = {"etapas": self.stages}
        if self.preview:
            result["previa"] = {"historias": self.preview, "total": len(self.preview)}
        with self.container.uow() as uow:
            uow.jobs.update(self.job_id, {"resultado": result, "atualizado_em": utc_now_iso()})


class StoryPreviewListener:
    """``StreamListener`` de um lote da geração: cada história completa na resposta vai para a prévia."""

    def __init__(self, progress: JobProgress, batch: int) -> None:
        self.progress = progress
        self.batch = batch
        self.reader = PartialListReader("historias")

    def reset(self) -> None:
        self.reader.reset()
        self.progress.drop_batch(self.batch)

    def feed(self, chunk: str) -> None:
        items = [item for raw in self.reader.feed(chunk) if (item := preview_item(raw, self.batch))]
        if items:
            self.progress.add_preview(items)
