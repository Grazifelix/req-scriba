"""Registro de uso para o estudo de caso: eventos de requisição (middleware), status das HU, exclusões, modelo e
versão do prompt nos jobs e proposta original da IA preservada na edição."""

import json
import sqlite3

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app.api import usage as usage_api  # noqa: E402
from app.core.time import utc_now_iso  # noqa: E402
from app.db.database import Database  # noqa: E402
from app.domain.enums import StoryStatus  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.analysis import AnalysisService  # noqa: E402
from app.services.criteria import run_criteria_generation, start_criteria_generation  # noqa: E402
from app.services.generation import run_generation, start_generation  # noqa: E402
from app.services.projects import ProjectService  # noqa: E402
from app.services.stories import StoryService  # noqa: E402
from app.services.updates import UpdateService  # noqa: E402
from app.services.versioning import snapshot  # noqa: E402
from tests.conftest import PASSWORD, ensure_approved_analysis, upload_document  # noqa: E402
from tests.test_db_migration import OLD_SUGGESTIONS_DDL, legacy_database  # noqa: E402

API = "/api/v1"
MARKER = "MARCADORSECRETO"


@pytest.fixture
def client(container, auth_headers):
    with TestClient(create_app(container=container), raise_server_exceptions=False, headers=auth_headers) as test_client:
        yield test_client


def events(container, kind=None):
    with container.uow() as uow:
        rows = uow.conn.execute("SELECT * FROM eventos_uso ORDER BY id").fetchall()
    result = [{**dict(r), "detalhes": json.loads(r["detalhes"])} for r in rows]
    return [e for e in result if kind is None or e["tipo"] == kind]


def create_story(client, project_id, **fields):
    body = {"perfil": "coordenador pedagógico", "funcionalidade": "emitir o boletim da turma",
            "beneficio": "acompanhar o desempenho", **fields}
    response = client.post(f"{API}/projetos/{project_id}/historias", json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def pending_suggestion(container, story_id, proposal_changes=None):
    """Proposta pendente de complementação gravada direto no banco (o que o job de atualização faria)."""
    with container.uow() as uow:
        story = uow.stories.get(story_id)
        current = snapshot(story)
        proposal = {**current, **(proposal_changes or {})}
        now = utc_now_iso()
        return uow.suggestions.insert({
            "projeto_id": story["projeto_id"], "historia_id": story_id, "tipo": "complementacao",
            "justificativa": "j", "conteudo_atual": current, "conteudo_proposto": proposal, "evidencias": [],
            "fontes": [], "status": "pendente", "editada": 0, "versao_base": story["versao_atual"],
            "criado_em": now, "atualizado_em": now,
        })


# -- A2: middleware de requisições ----------------------------------------------------------------------------
def test_successful_post_records_one_event_with_route_template(client, container, user):
    response = client.post(f"{API}/projetos", json={"titulo": "Escola"})
    project_id = response.json()["id"]
    [event] = events(container)
    assert event["tipo"] == "requisicao" and event["metodo"] == "POST"
    assert event["rota"] == f"{API}/projetos" and event["status_http"] == 201
    assert event["projeto_id"] == project_id  # id devolvido (a rota não tem projeto)
    assert event["usuario_id"] == user["id"] and event["responsavel"] == user["nome"]
    assert event["duracao_ms"] >= 0 and event["criado_em"]

    client.post(f"{API}/projetos/{project_id}/historias", json={"funcionalidade": "emitir o boletim"})
    last = events(container)[-1]
    assert last["rota"] == f"{API}/projetos/{{projeto_id}}/historias"  # molde, nunca a URL com valores
    assert (last["entidade"], last["entidade_id"], last["projeto_id"]) == ("projeto", str(project_id), project_id)


def test_client_error_records_status_and_error_code(client, container, project_id):
    response = client.post(f"{API}/historias/999999/avaliar")
    assert response.status_code == 404
    response = client.post(f"{API}/projetos/{project_id}/historias/gerar", json={"audio_ids": [], "documento_ids": []})
    assert response.status_code == 422
    missing, invalid = events(container)
    assert (missing["status_http"], missing["detalhes"]["codigo"]) == (404, "nao_encontrado")
    assert (missing["entidade"], missing["entidade_id"], missing["projeto_id"]) == ("historia", "999999", None)
    assert (invalid["status_http"], invalid["detalhes"]["codigo"], invalid["projeto_id"]) == (422, "validacao", project_id)


def test_llm_failure_records_502_with_model_and_prompt_versions(client, container, project_id):
    story_id = create_story(client, project_id)
    container.llm.model = "modelo-teste"
    container.llm.fail = True
    assert client.post(f"{API}/historias/{story_id}/avaliar").status_code == 502
    event = events(container)[-1]
    assert event["rota"] == f"{API}/historias/{{historia_id}}/avaliar" and event["status_http"] == 502
    assert event["detalhes"]["codigo"] == "servico_externo" and event["detalhes"]["modelo"] == "modelo-teste"
    assert set(event["detalhes"]["versoes_prompt"]) == {"geral", "AVALIACAO_QUS_CONJUNTO", "QUS_INDIVIDUAL"}
    assert event["projeto_id"] == project_id


def test_unexpected_error_records_500(client, container):
    def explode() -> None:
        raise RuntimeError("falha inesperada")

    client.app.add_api_route(f"{API}/falha-registro", explode, methods=["POST"])
    assert client.post(f"{API}/falha-registro").status_code == 500
    [event] = events(container)
    assert (event["rota"], event["status_http"], event["detalhes"]["codigo"]) == (
        f"{API}/falha-registro", 500, "erro_interno")


def test_reads_and_auth_routes_are_not_recorded(client, container, project_id, user):
    client.get(f"{API}/projetos")
    client.get(f"{API}/projetos/{project_id}")
    client.post(f"{API}/auth/login", json={"email": user["email"], "senha": PASSWORD})
    client.post(f"{API}/auth/cadastro", json={"nome": "Bia", "email": "bia@exemplo.com", "senha": PASSWORD})
    client.post(f"{API}/nao-existe")
    assert events(container) == []


def test_job_request_records_job_id(client, container, project_id, document_id):
    response = client.post(f"{API}/projetos/{project_id}/analises/gerar", json={"documento_ids": [document_id]})
    assert response.status_code == 202
    event = events(container)[-1]
    assert event["detalhes"] == {"job_id": response.json()["id"]}


def test_failure_to_record_does_not_change_the_response(client, container, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(usage_api.usage, "record", broken)
    response = client.post(f"{API}/projetos", json={"titulo": "Escola"})
    assert response.status_code == 201 and response.json()["titulo"] == "Escola"
    assert events(container) == []
    assert "Falha ao registrar o uso" in caplog.text


def test_events_never_contain_content(client, container, project_id):
    story_id = create_story(client, project_id, titulo=f"Titulo {MARKER}", funcionalidade=f"emitir {MARKER}")
    client.patch(f"{API}/historias/{story_id}", json={"beneficio": f"ver {MARKER}"})
    suggestion_id = pending_suggestion(container, story_id)
    client.patch(f"{API}/sugestoes-atualizacao/{suggestion_id}", json={"titulo": f"Novo {MARKER}"})
    client.post(f"{API}/sugestoes-atualizacao/{suggestion_id}/rejeitar", json={"motivo": f"motivo {MARKER}"})
    document = client.post(f"{API}/projetos/{project_id}/documentos",
                           files={"arquivo": (f"{MARKER}.txt", f"texto {MARKER}".encode(), "text/plain")})
    client.delete(f"{API}/documentos/{document.json()['id']}")
    client.post(f"{API}/historias/{story_id}/desaprovar")
    with container.uow() as uow:
        dump = json.dumps([dict(r) for r in uow.conn.execute("SELECT * FROM eventos_uso")], ensure_ascii=False)
    assert len(events(container)) >= 7 and MARKER not in dump


# -- A3: modelo e versões de prompt nos jobs ------------------------------------------------------------------
def test_completed_and_failed_jobs_record_model_and_prompt_versions(container, project_id, audio_id):
    container.llm.model = "modelo-teste"
    ensure_approved_analysis(container, project_id)
    with container.uow() as uow:
        job = start_generation(uow, project_id, [audio_id], [], "ana")
    run_generation(container, job["id"])
    with container.uow() as uow:
        result = uow.jobs.get(job["id"])["resultado"]
    assert result["modelo"] == "modelo-teste"
    assert {"geral", "GERACAO_US_QUS", "QUS_INDIVIDUAL"} <= set(result["versoes_prompt"])
    assert "ANALISE_IMPACTO_FONTES" not in result["versoes_prompt"]  # só os prompts que o job usa

    container.llm.fail = True
    with container.uow() as uow:
        job = start_criteria_generation(uow, project_id, [], True, "ana")
    run_criteria_generation(container, job["id"])
    with container.uow() as uow:
        failed = uow.jobs.get(job["id"])
    assert failed["status"] == "erro", failed
    assert failed["resultado"]["modelo"] == "modelo-teste"
    # o SYSTEM ("geral") entra em toda chamada ao LLM, então todo job registra a versão dele
    assert failed["resultado"]["versoes_prompt"] == {"geral": "5.1", "GERACAO_CRITERIOS_ACEITACAO": "1.1"}


def test_job_without_model_attribute_records_none(container, project_id, audio_id, client):
    ensure_approved_analysis(container, project_id)
    response = client.post(f"{API}/projetos/{project_id}/historias/gerar", json={"audio_ids": [audio_id]})
    job = client.get(f"{API}/jobs/{response.json()['id']}").json()
    assert job["resultado"]["modelo"] is None and job["resultado"]["versoes_prompt"]["GERACAO_US_QUS"]


# -- A4: aprovar e desaprovar ---------------------------------------------------------------------------------
def test_approve_and_disapprove_record_status_history(client, container, project_id, user):
    story_id = create_story(client, project_id)
    client.post(f"{API}/historias/{story_id}/aprovar")
    pending_suggestion(container, story_id, {"titulo": "Outro"})
    pending_suggestion(container, story_id, {"titulo": "Mais um"})
    client.post(f"{API}/historias/{story_id}/desaprovar")
    approved, rejected = events(container, "historia_status")
    assert (approved["entidade"], approved["entidade_id"], approved["projeto_id"]) == ("historia", str(story_id), project_id)
    assert approved["responsavel"] == user["nome"]
    assert approved["detalhes"] == {"de": "em_revisao", "para": "aprovada", "versao": 1, "propostas_canceladas": 0}
    assert rejected["detalhes"] == {"de": "aprovada", "para": "desaprovada", "versao": 1, "propostas_canceladas": 2}


def test_status_event_is_part_of_the_transaction(container, project_id):
    with container.uow() as uow:
        story_id = StoryService(uow).create_manual(project_id, {"funcionalidade": "emitir o boletim"}, "ana")["id"]
    uow = container.uow()
    try:
        StoryService(uow).set_status(story_id, StoryStatus.APPROVED, "ana")
        uow.rollback()
    finally:
        uow.close()
    assert events(container, "historia_status") == []


# -- A5: exclusões --------------------------------------------------------------------------------------------
def test_each_deletion_records_its_event(client, container, project_id, audio_id):
    document_id = upload_document(container, project_id)
    with container.uow() as uow:
        analysis = AnalysisService(uow).create(project_id, {"sistema": "x", "itens": [
            {"tipo": "usuario", "texto": "coordenador"}, {"tipo": "funcionalidade", "texto": "emitir boletim"}]}, "ana")
    item_id = analysis["itens"][0]["id"]  # o usuário (primeiro na ordem dos tipos)
    assert client.delete(f"{API}/analises/{analysis['id']}/itens/{item_id}").status_code == 204
    assert client.delete(f"{API}/analises/{analysis['id']}").status_code == 204
    assert client.delete(f"{API}/audios/{audio_id}").status_code == 204
    assert client.delete(f"{API}/documentos/{document_id}").status_code == 204
    item, analysis_event, audio, document = events(container, "exclusao")
    assert item["entidade"] == "item_analise" and item["detalhes"] == {
        "analise_id": analysis["id"], "tipo": "usuario", "origem": "manual", "editado": 0}
    assert analysis_event["detalhes"] == {"origem": "manual", "revisada": 0, "total_itens": 1}
    assert audio["entidade"] == "audio" and audio["detalhes"]["status"] == "concluido"
    assert set(audio["detalhes"]) == {"status", "tamanho_bytes", "duracao_segundos", "historias_com_evidencia"}
    assert document["entidade"] == "documento" and document["detalhes"]["historias_com_evidencia"] == 0
    assert set(document["detalhes"]) == {"status", "tamanho_bytes", "total_paginas", "historias_com_evidencia"}
    assert all(e["projeto_id"] == project_id and e["responsavel"] for e in (item, analysis_event, audio, document))


def test_deleted_source_counts_stories_that_used_it_as_evidence(container, project_id, audio_id):
    ensure_approved_analysis(container, project_id)
    with container.uow() as uow:
        job = start_generation(uow, project_id, [audio_id], [], "ana")
    run_generation(container, job["id"])
    from app.services.audios import AudioService
    with container.uow() as uow:
        AudioService(uow, container).delete(audio_id, "ana")
    [event] = events(container, "exclusao")
    assert event["detalhes"]["historias_com_evidencia"] >= 1


def test_project_deletion_event_survives_the_cascade(client, container, project_id, audio_id):
    create_story(client, project_id)
    assert client.delete(f"{API}/projetos/{project_id}").status_code == 204
    with container.uow() as uow:
        assert uow.projects.get(project_id) is None
    [deleted] = events(container, "exclusao")
    assert (deleted["entidade"], deleted["projeto_id"]) == ("projeto", project_id)
    assert deleted["detalhes"] == {"total_audios": 1, "total_documentos": 0, "total_historias": 1, "total_propostas": 0}
    assert any(e["tipo"] == "requisicao" and e["metodo"] == "DELETE" and e["projeto_id"] == project_id
               for e in events(container))


# -- A6: proposta original da IA -------------------------------------------------------------------------------
def original_and_current(container, suggestion_id):
    with container.uow() as uow:
        row = uow.suggestions.get(suggestion_id)
    return row["conteudo_proposto_original"], row["conteudo_proposto"]


def test_editing_twice_keeps_the_ai_proposal(container, project_id):
    with container.uow() as uow:
        story_id = StoryService(uow).create_manual(project_id, {"funcionalidade": "emitir o boletim"}, "ana")["id"]
    suggestion_id = pending_suggestion(container, story_id, {"titulo": "Proposta da IA"})
    with container.uow() as uow:
        UpdateService(uow).edit(suggestion_id, {"titulo": "Primeiro ajuste"})
        UpdateService(uow).edit(suggestion_id, {"titulo": "Segundo ajuste"})
        detail = UpdateService(uow).approve(suggestion_id, "ana")
    original, current = original_and_current(container, suggestion_id)
    assert original["titulo"] == "Proposta da IA" and current["titulo"] == "Segundo ajuste"
    assert detail["conteudo_proposto_original"]["titulo"] == "Proposta da IA"


def test_approving_with_changes_keeps_the_original(container, project_id):
    with container.uow() as uow:
        story_id = StoryService(uow).create_manual(project_id, {"funcionalidade": "emitir o boletim"}, "ana")["id"]
    suggestion_id = pending_suggestion(container, story_id, {"titulo": "Proposta da IA"})
    with container.uow() as uow:
        UpdateService(uow).approve(suggestion_id, "ana", {"titulo": "Ajuste final"})
    original, current = original_and_current(container, suggestion_id)
    assert original["titulo"] == "Proposta da IA" and current["titulo"] == "Ajuste final"


def test_unedited_proposal_has_no_original(container, project_id):
    with container.uow() as uow:
        story_id = StoryService(uow).create_manual(project_id, {"funcionalidade": "emitir o boletim"}, "ana")["id"]
    suggestion_id = pending_suggestion(container, story_id, {"titulo": "Proposta da IA"})
    with container.uow() as uow:
        detail = UpdateService(uow).approve(suggestion_id, "ana")
    assert original_and_current(container, suggestion_id)[0] is None
    assert detail["conteudo_proposto_original"] is None


def test_old_database_gains_original_proposal_column_and_usage_table(tmp_path):
    path = tmp_path / "antigo.db"
    legacy_database(path)
    conn = sqlite3.connect(path)
    conn.executescript("DROP TABLE eventos_uso;" + OLD_SUGGESTIONS_DDL)  # tabela de sugestões sem a coluna nova
    conn.close()
    database = Database(path)
    database.initialize()
    database.initialize()  # idempotente
    conn = database.connect()
    try:
        assert "conteudo_proposto_original" in {r[1] for r in conn.execute("PRAGMA table_info(sugestoes_atualizacao)")}
        rows = conn.execute("SELECT justificativa, conteudo_proposto_original FROM sugestoes_atualizacao").fetchall()
        assert [tuple(r) for r in rows] == [("antiga", None)]  # dados preservados
        assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'eventos_uso'").fetchone()
    finally:
        conn.close()


def test_project_service_delete_without_author_still_records(container, project_id):
    with container.uow() as uow:
        ProjectService(uow, container).delete(project_id)
    [event] = events(container, "exclusao")
    assert event["responsavel"] is None and event["usuario_id"] is not None
