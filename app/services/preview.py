"""Progresso visível de um job em andamento: etapas e prévia do que o LLM está escrevendo.

A prévia é só leitura e provisória. Na geração, as histórias ainda passam por deduplicação, descarte das já
existentes, lacunas de conjunto e validação antes de serem gravadas; na análise das fontes, os itens ainda são
mesclados com a análise anterior (códigos FN/RN e edições do analista), por isso a prévia não traz códigos.
Ela fica em ``resultado.previa`` enquanto o job roda e sai do resultado quando o job termina.
"""

from __future__ import annotations

from typing import Any

from app.core.container import Container
from app.core.time import utc_now_iso
from app.llm.parsing import ANALYSIS_ITEM_TYPES, analysis_item, normalize_story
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


# Lista da resposta de análise (chaves do prompt, dentro de "analise") → tipo do item.
ANALYSIS_LISTS = {names[0]: kind for kind, names in ANALYSIS_ITEM_TYPES.items()}


def analysis_preview_item(list_key: str, raw: dict[str, Any], batch: int) -> dict[str, Any] | None:
    """Item da análise normalizado como o gravado, sem código (a mescla com a análise anterior pode mudá-lo)."""
    kind = ANALYSIS_LISTS.get(list_key)
    item = analysis_item(kind, raw, set()) if kind else None
    if item is None:
        return None
    return {"lote": batch, "tipo": kind, "texto": item["texto"], "complemento": item["complemento"]}


class JobProgress:
    """Grava ``resultado.etapas`` e ``resultado.previa`` juntos: um não apaga o outro.

    ``preview_key``: lista da prévia em ``resultado.previa`` ("historias" na geração, "itens" na análise)."""

    def __init__(self, container: Container, job_id: str, preview_key: str = "historias") -> None:
        self.container = container
        self.job_id = job_id
        self.preview_key = preview_key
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
        result: dict[str, Any] = {"etapas": self.stages} if self.stages else {}
        if self.preview:
            result["previa"] = {self.preview_key: self.preview, "total": len(self.preview)}
        with self.container.uow() as uow:
            uow.jobs.update(self.job_id, {"resultado": result, "atualizado_em": utc_now_iso()})


class StoryPreviewListener:
    """``StreamListener`` de um lote da geração: cada história completa na resposta vai para a prévia."""

    def __init__(self, progress: JobProgress, batch: int) -> None:
        self.progress = progress
        self.batch = batch
        self.reader = PartialListReader(["historias"])

    def reset(self) -> None:
        self.reader.reset()
        self.progress.drop_batch(self.batch)

    def feed(self, chunk: str) -> None:
        items = [item for _, raw in self.reader.feed(chunk) if (item := preview_item(raw, self.batch))]
        if items:
            self.progress.add_preview(items)


class AnalysisPreviewListener(StoryPreviewListener):
    """``StreamListener`` de um lote da análise das fontes: cada item completo das listas de "analise"."""

    def __init__(self, progress: JobProgress, batch: int) -> None:
        super().__init__(progress, batch)
        self.reader = PartialListReader(ANALYSIS_LISTS, parent=("analise",))

    def feed(self, chunk: str) -> None:
        items = [item for key, raw in self.reader.feed(chunk)
                 if (item := analysis_preview_item(key, raw, self.batch))]
        if items:
            self.progress.add_preview(items)
