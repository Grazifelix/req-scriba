"""Jobs assíncronos persistidos (geração de histórias e análise de atualização)."""

from __future__ import annotations

import uuid
from typing import Any

from app.core.errors import BusinessValidationError, NotFoundError
from app.core.time import utc_now_iso
from app.db.unit_of_work import UnitOfWork
from app.domain.enums import JobStatus, JobType, SourceStatus
from app.services import presenters
from app.llm import prompts
from app.services.common import require_project
from app.services.usage import llm_metadata


def validate_sources(uow: UnitOfWork, project_id: int, audio_ids: list[int], document_ids: list[int]) -> None:
    """RN11: fontes precisam existir, pertencer ao projeto e estar com status 'concluido'."""
    if not audio_ids and not document_ids:
        raise BusinessValidationError("Selecione ao menos uma fonte (áudio ou documento).")
    problems = []
    found_audios = {a["id"]: a for a in uow.audios.list_by_ids(audio_ids)}
    found_docs = {d["id"]: d for d in uow.documents.list_by_ids(document_ids)}
    for kind, ids, found in (("audio", audio_ids, found_audios), ("documento", document_ids, found_docs)):
        for source_id in ids:
            source = found.get(source_id)
            if not source or source["projeto_id"] != project_id:
                problems.append({"fonte": f"{kind}:{source_id}", "motivo": "não encontrada neste projeto"})
            elif source["status"] != SourceStatus.COMPLETED.value:
                problems.append({
                    "fonte": f"{kind}:{source_id}",
                    "motivo": f"status '{source['status']}' — apenas fontes concluídas podem ser usadas",
                    "mensagem_erro": source["mensagem_erro"],
                })
    if problems:
        raise BusinessValidationError("Há fontes inválidas na seleção.", {"fontes": problems})


# Prompts que cada tipo de job chama (chaves de ``prompts.prompt_versions``), registrados no resultado ao
# concluir ou falhar. Etapas opcionais (critérios e auditoria na geração) entram: ``resultado.etapas`` diz se rodaram.
JOB_PROMPTS: dict[str, tuple[str, ...]] = {
    JobType.STORY_GENERATION.value: (
        prompts.CODE_PROMPTS, "GERACAO_US_QUS", "QUS_INDIVIDUAL", "QUS_CONJUNTO", "GERACAO_CRITERIOS_ACEITACAO",
        "VALIDACAO_EVIDENCIAS",
    ),
    JobType.SOURCE_ANALYSIS.value: (prompts.CODE_PROMPTS,),
    JobType.UPDATE_ANALYSIS.value: (prompts.CODE_PROMPTS, "ANALISE_IMPACTO_FONTES", "QUS_INDIVIDUAL"),
    JobType.CRITERIA_GENERATION.value: (prompts.CODE_PROMPTS, "GERACAO_CRITERIOS_ACEITACAO"),
    JobType.QUALITY_EVALUATION.value: (prompts.CODE_PROMPTS, "AVALIACAO_QUS_CONJUNTO", "QUS_INDIVIDUAL"),
    JobType.EVIDENCE_AUDIT.value: (prompts.CODE_PROMPTS, "VALIDACAO_EVIDENCIAS"),
}


class JobService:
    def __init__(self, uow: UnitOfWork, llm: Any = None) -> None:
        """``llm``: adaptador do LLM do container, só para registrar o modelo no resultado do job ao terminar."""
        self.uow = uow
        self.llm = llm

    def create(self, project_id: int, job_type: JobType, params: dict) -> dict:
        require_project(self.uow, project_id)
        now = utc_now_iso()
        job_id = uuid.uuid4().hex
        self.uow.jobs.insert({
            "id": job_id, "projeto_id": project_id, "tipo": job_type.value, "status": JobStatus.PENDING.value,
            "parametros": params, "criado_em": now, "atualizado_em": now,
        })
        return self.uow.jobs.get(job_id)

    def get(self, job_id: str) -> dict:
        job = self.uow.jobs.get(job_id)
        if not job:
            raise NotFoundError.for_entity("Job", job_id)
        return presenters.job(job)

    def list(self, project_id: int) -> dict:
        require_project(self.uow, project_id)
        return presenters.listing([presenters.job(j) for j in self.uow.jobs.list_by_project(project_id)])

    def mark(self, job_id: str, status: JobStatus, result: dict | None = None, error: str | None = None) -> None:
        """Ao concluir ou falhar, o resultado ganha ``modelo`` e ``versoes_prompt`` (só registro; sem ``result``,
        eles entram no resultado que o job já tinha, como as etapas gravadas durante o processamento)."""
        now = utc_now_iso()
        values: dict[str, Any] = {"status": status.value, "atualizado_em": now}
        if result is not None:
            values["resultado"] = result
        if error is not None:
            values["mensagem_erro"] = error
        if status in (JobStatus.COMPLETED, JobStatus.ERROR):
            values["concluido_em"] = now
            values["resultado"] = self._with_llm_metadata(job_id, result)
        self.uow.jobs.update(job_id, values)

    def _with_llm_metadata(self, job_id: str, result: dict | None) -> dict | None:
        job = self.uow.jobs.get(job_id)
        if not job:
            return result
        base = result if result is not None else (job["resultado"] or {})
        return {**base, **llm_metadata(self.llm, JOB_PROMPTS.get(job["tipo"], ()))}

    def fail_orphaned(self) -> int:
        """Na inicialização da API: jobs ainda pendentes/processando ficaram sem tarefa (rodam no processo da
        API) e viram 'erro'. Sem isso, um job órfão bloquearia para sempre a edição da análise do projeto."""
        orphaned = self.uow.jobs.list_unfinished()
        for job in orphaned:
            self.mark(job["id"], JobStatus.ERROR, error="Interrompido: a API foi reiniciada antes do fim do processamento.")
        return len(orphaned)
