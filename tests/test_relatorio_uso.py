"""Relatório de uso por projeto (app/workers/relatorio_uso.py). Só usa sqlite3: monta o banco pelo schema.sql."""

from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from app.workers import relatorio_uso as rel

SCHEMA = Path(rel.__file__).resolve().parents[1] / "db" / "schema.sql"
T0 = "2026-12-08T12:00:00+00:00"  # 09:00 em Brasília


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "reqscriba.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    ins = conn.execute
    for uid, nome, email in ((1, "Ana Souza", "ana@exemplo.com"), (2, "Bia", "bia@exemplo.com")):
        ins("INSERT INTO usuarios (id, nome, email, senha_hash, criado_em, atualizado_em) VALUES (?,?,?,?,?,?)",
            (uid, nome, email, "x", T0, T0))
    for pid, uid, titulo in ((10, 1, "Sistema escolar SECRETO"), (11, 1, "Outro"), (20, 2, "Da Bia")):
        ins("INSERT INTO projetos (id, usuario_id, titulo, criado_em, atualizado_em) VALUES (?,?,?,?,?)",
            (pid, uid, titulo, T0, T0))
    ins("INSERT INTO documentos (id, projeto_id, nome_arquivo, caminho_arquivo, tamanho_bytes, status, total_paginas,"
        " criado_em, atualizado_em, processado_em) VALUES (1, 10, 'ata_confidencial.pdf', 'x', 100, 'concluido', 3,"
        " ?, ?, '2026-12-08T12:00:30+00:00')", (T0, T0))
    ins("INSERT INTO jobs (id, projeto_id, tipo, status, parametros, resultado, criado_em, atualizado_em, concluido_em)"
        " VALUES ('j1', 10, 'geracao_historias', 'concluido', ?, ?, '2026-12-08T12:01:00+00:00',"
        " '2026-12-08T12:03:00+00:00', '2026-12-08T12:03:00+00:00')",
        (json.dumps({"documento_ids": [1], "responsavel": "Ana Souza"}),
         json.dumps({"total": 1, "historias_criadas": [100], "duracao_total_s": 118.5,
                     "etapas": [{"etapa": "geracao_us", "status": "concluida", "duracao_s": 90.0}]})))
    ins("INSERT INTO historias (id, projeto_id, codigo, titulo, historia, status, origem, versao_atual, criado_em,"
        " atualizado_em) VALUES (100, 10, 'US01', 'Boletim', 'Como coordenador, quero o boletim SECRETO', 'aprovada',"
        " 'ia', 2, '2026-12-08T12:03:00+00:00', '2026-12-09T13:00:00+00:00')")
    for numero, tipo, origem, resp, quando in (
        (1, "automatica", "geracao_ia", "sistema", "2026-12-08T12:03:00+00:00"),
        (2, "manual", "edicao_manual", "Ana Souza", "2026-12-09T13:00:00+00:00"),
    ):
        ins("INSERT INTO versoes_historia (historia_id, numero, tipo_alteracao, origem_alteracao, conteudo, responsavel,"
            " criado_em) VALUES (100, ?, ?, ?, ?, ?, ?)",
            (numero, tipo, origem, json.dumps({"historia": "texto SECRETO"}), resp, quando))
    ins("INSERT INTO criterios_aceitacao (historia_id, codigo, posicao, titulo, criterio, origem, versao_historia,"
        " status, criado_em, atualizado_em) VALUES (100, 'CA01', 1, 't', 'Dado SECRETO', 'ia', 1, 'vigente', ?, ?)",
        ("2026-12-09T12:30:00+00:00", "2026-12-09T12:30:00+00:00"))
    ins("INSERT INTO sugestoes_atualizacao (projeto_id, historia_id, tipo, justificativa, conteudo_proposto, status,"
        " editada, decidido_por, decidido_em, motivo_decisao, criado_em, atualizado_em) VALUES (10, 100, 'contradicao',"
        " 'j', '{}', 'rejeitada', 0, 'Ana Souza', '2026-12-10T14:10:00+00:00', 'motivo SECRETO',"
        " '2026-12-10T14:00:00+00:00', '2026-12-10T14:10:00+00:00')")
    ins("INSERT INTO auditorias_evidencia (historia_id, versao_historia, origem, revisoes, criado_em)"
        " VALUES (100, 2, 'sob_demanda', ?, '2026-12-09T13:05:00+00:00')",
        (json.dumps([{"item": "componente:perfil", "decisao": "contesta", "observacao": "obs SECRETA",
                      "responsavel": "Fulano", "data_hora": "2026-12-09T13:06:00+00:00"}]),))
    ins("INSERT INTO historias (id, projeto_id, codigo, titulo, historia, status, origem, criado_em, atualizado_em)"
        " VALUES (200, 20, 'US01', 'x', 'x', 'rascunho', 'ia', ?, ?)", (T0, T0))
    conn.commit()
    conn.close()
    return path


def test_report_per_project_is_anonymized_and_without_content(db, tmp_path):
    folders = rel.generate(db, "ANA@exemplo.com", "P1", tmp_path / "out", now=datetime(2026, 12, 10, 20, 0))
    assert [f.name for f in folders] == ["P1_projeto1_20261210-200000", "P1_projeto2_20261210-200000"]
    folder = folders[0]

    text = "".join(p.read_text(encoding="utf-8-sig") for p in folder.iterdir())
    assert "SECRET" not in text and "ata_confidencial" not in text and "Ana Souza" not in text

    versions = _read(folder / "versoes.csv")
    assert [(v["versao"], v["responsavel"]) for v in versions] == [("1", "sistema"), ("2", "P1")]
    assert _read(folder / "revisoes_auditoria.csv")[0]["responsavel"] == "outro"

    job = _read(folder / "jobs.csv")[0]
    assert job["duracao_s"] == "118.5" and job["responsavel"] == "P1" and job["n_documentos"] == "1"
    assert json.loads(job["etapas"])["geracao_us"]["duracao_s"] == 90.0

    suggestion = _read(folder / "sugestoes.csv")[0]
    assert (suggestion["status"], suggestion["tempo_ate_decisao_s"], suggestion["tem_motivo"]) == ("rejeitada", "600.0", "1")

    events = _read(folder / "eventos.csv")
    assert events[0]["data_hora"] == "2026-12-08 09:00:00"  # horário de Brasília
    assert [e["dia"] for e in events] == sorted(e["dia"] for e in events)
    days = {r["dia"] for r in _read(folder / "resumo_por_dia.csv")}
    assert days == {"2026-12-08", "2026-12-09", "2026-12-10"}

    summary = {r["indicador"]: r["valor"] for r in _read(folder / "resumo.csv")}
    assert summary["dias_com_atividade"] == "3"
    assert summary["historias_com_edicao_manual"] == "1"
    assert json.loads(summary["propostas_por_status"]) == {"rejeitada": 1}
    meta = json.loads((folder / "metadados.json").read_text(encoding="utf-8"))
    assert meta["participante"] == "P1" and meta["limites"]

    # Projeto de outro usuário não entra; o segundo projeto da Ana sai vazio, mas com os cabeçalhos.
    assert _read(folders[1] / "historias.csv") == []


def test_single_project_and_content_flag(db, tmp_path):
    [folder] = rel.generate(db, "ana@exemplo.com", "P1", tmp_path / "out", project_id=10, with_content=True)
    assert _read(folder / "historias.csv")[0]["texto"] == "Como coordenador, quero o boletim SECRETO"
    assert _read(folder / "fontes.csv")[0]["nome_arquivo"] == "ata_confidencial.pdf"
    assert _read(folder / "sugestoes.csv")[0]["motivo_decisao"] == "motivo SECRETO"


def test_project_of_another_user_is_refused(db, tmp_path):
    with pytest.raises(LookupError):
        rel.generate(db, "ana@exemplo.com", "P1", tmp_path / "out", project_id=20)
    with pytest.raises(LookupError):
        rel.generate(db, "ninguem@exemplo.com", "P9", tmp_path / "out")


def test_cli_returns_error_code(db, tmp_path, capsys):
    assert rel.main(["--email", "ana@exemplo.com", "--codigo", "P1", "--db", str(db),
                     "--saida", str(tmp_path / "out")]) == 0
    assert "Relatório gerado em" in capsys.readouterr().out
    assert rel.main(["--email", "x@y.com", "--codigo", "P1", "--db", str(db)]) == 1


# -- Registro de uso (eventos_uso) e intervenções -----------------------------------------------------------------
def _story(title: str, profile: str, feature: str, benefit: str, criteria: list[tuple[str, str]]) -> dict:
    return {"titulo": title, "perfil": profile, "funcionalidade": feature, "beneficio": benefit,
            "historia": f"Como {profile}, quero {feature}, para {benefit}.",
            "criterios_aceitacao": [{"id": code, "titulo": f"T {code}", "criterio": text} for code, text in criteria]}


V1 = _story("Boletim SECRETO", "coordenador", "emitir o boletim SECRETO", "acompanhar notas", [
    ("CA01", "Dado a turma, quando emitir, então gera PDF SECRETO."),
    ("CA02", "Dado o bimestre, quando fechar, então libera SECRETO."),
    ("CA03", "Dado um erro, quando falhar, então avisa SECRETO."),
])
# Edição manual: título só com espaços a mais (não conta), benefício alterado, CA01 alterado, CA02 removido, o antigo
# CA03 (mesmo texto) passa a CA02 e entra um critério novo.
V2 = {**_story("  Boletim   SECRETO ", "coordenador", "emitir o boletim SECRETO", "acompanhar o desempenho SECRETO", [
    ("CA01", "Dado a turma, quando emitir, então gera PDF assinado SECRETO."),
    ("CA02", "Dado um erro, quando falhar, então avisa SECRETO."),
    ("CA03", "Dado o aluno, quando consultar, então vê a média SECRETO."),
])}
AI_PROPOSAL = {**V2, "funcionalidade": "emitir o boletim em PDF SECRETO",
               "historia": "Como coordenador, quero emitir o boletim em PDF SECRETO, para acompanhar o desempenho SECRETO."}
V3 = {**V2, "funcionalidade": "emitir o boletim em PDF e CSV SECRETO",
      "historia": "Como coordenador, quero emitir o boletim em PDF e CSV SECRETO, para acompanhar o desempenho SECRETO."}
ROUTE = "/api/v1/historias/{historia_id}"


def _usage(ins, kind, when, project=10, **fields):
    data = {"tipo": kind, "projeto_id": project, "criado_em": when, "detalhes": json.dumps(fields.pop("detalhes", {})),
            **fields}
    ins(f"INSERT INTO eventos_uso ({', '.join(data)}) VALUES ({', '.join('?' for _ in data)})", tuple(data.values()))


@pytest.fixture
def rich_db(db: Path) -> Path:
    conn = sqlite3.connect(db)
    ins = conn.execute
    ins("INSERT INTO historias (id, projeto_id, codigo, titulo, historia, status, origem, versao_atual, criado_em,"
        " atualizado_em) VALUES (300, 10, 'US-300', 'Boletim', 'x SECRETO', 'desaprovada', 'ia', 6, ?, ?)", (T0, T0))
    ins("INSERT INTO historias (id, projeto_id, codigo, titulo, historia, status, origem, versao_atual, criado_em,"
        " atualizado_em) VALUES (301, 10, 'US-301', 'Manual', 'y SECRETO', 'em_revisao', 'manual', 1, ?, ?)", (T0, T0))
    for sid, original in ((500, json.dumps(AI_PROPOSAL)), (501, None)):
        ins("INSERT INTO sugestoes_atualizacao (id, projeto_id, historia_id, tipo, justificativa, conteudo_proposto,"
            " conteudo_proposto_original, status, editada, decidido_por, decidido_em, criado_em, atualizado_em)"
            " VALUES (?, 10, 300, 'modificacao', 'j', ?, ?, 'aprovada', 1, 'Ana Souza', ?, ?, ?)",
            (sid, json.dumps(V3), original, "2026-12-10T13:00:00+00:00", T0, T0))
    versions = [
        (300, 1, "automatica", "geracao_ia", V1, "sistema", None, "2026-12-08T12:10:00+00:00"),
        (300, 2, "manual", "edicao_manual", V2, "Ana Souza", None, "2026-12-09T12:10:00+00:00"),
        (300, 3, "automatica", "sugestao_ia_editada", V3, "Ana Souza", 500, "2026-12-10T13:00:00+00:00"),
        (300, 4, "automatica", "geracao_criterios_ia", {**V3, "titulo": "IA SECRETO"}, "sistema", None,
         "2026-12-10T13:10:00+00:00"),
        (300, 5, "automatica", "sugestao_ia_editada", V3, "Ana Souza", 501, "2026-12-10T13:20:00+00:00"),
        (300, 6, "automatica", "reescrita_ia_aceita", V1, "Ana Souza", None, "2026-12-10T13:30:00+00:00"),
        (301, 1, "manual", "criacao_manual", V1, "Ana Souza", None, "2026-12-09T15:00:00+00:00"),
    ]
    for story, number, kind, origin, content, author, suggestion, when in versions:
        ins("INSERT INTO versoes_historia (historia_id, numero, tipo_alteracao, origem_alteracao, conteudo, responsavel,"
            " sugestao_atualizacao_id, observacao, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, 'obs SECRETA', ?)",
            (story, number, kind, origin, json.dumps(content), author, suggestion, when))
    ins("INSERT INTO jobs (id, projeto_id, tipo, status, parametros, resultado, criado_em, atualizado_em, concluido_em)"
        " VALUES ('j2', 10, 'geracao_criterios', 'erro', '{}', ?, ?, ?, ?)",
        (json.dumps({"modelo": "qwen3.8:27b", "versoes_prompt": {"GERACAO_CRITERIOS_ACEITACAO": "1.1"}}), T0, T0, T0))
    llm = {"modelo": "qwen3.8:27b", "versoes_prompt": {"geral": "5.0", "AVALIACAO_QUS_CONJUNTO": "1.0"}}
    _usage(ins, "requisicao", "2026-12-09T12:00:00+00:00", metodo="POST", rota=f"{ROUTE}/aprovar", status_http=200,
           duracao_ms=120, entidade="historia", entidade_id="300", responsavel="Ana Souza", usuario_id=1)
    _usage(ins, "requisicao", "2026-12-09T12:01:00+00:00", metodo="POST", rota=f"{ROUTE}/avaliar", status_http=502,
           duracao_ms=30500, entidade="historia", entidade_id="300", responsavel="Ana Souza",
           detalhes={"codigo": "servico_externo", **llm})
    _usage(ins, "requisicao", "2026-12-09T12:02:00+00:00", metodo="POST", rota=f"{ROUTE}/criterios/gerar",
           status_http=200, duracao_ms=45000, entidade="historia", entidade_id="300", responsavel="Ana Souza",
           detalhes={"modelo": "qwen3.8:27b", "versoes_prompt": {"GERACAO_CRITERIOS_ACEITACAO": "1.1"}})
    _usage(ins, "requisicao", "2026-12-09T12:03:00+00:00", metodo="POST",
           rota="/api/v1/projetos/{projeto_id}/historias/gerar", status_http=202, duracao_ms=80, entidade="projeto",
           entidade_id="10", responsavel="Ana Souza", detalhes={"job_id": "j1"})
    _usage(ins, "requisicao", "2026-12-09T12:04:00+00:00", metodo="PATCH", rota="/api/v1/rota/{x}/nova",
           status_http=200, duracao_ms=5, responsavel="Ana Souza")
    _usage(ins, "historia_status", "2026-12-09T12:00:00+00:00", entidade="historia", entidade_id="300",
           responsavel="Ana Souza", detalhes={"de": "em_revisao", "para": "aprovada", "versao": 1, "propostas_canceladas": 0})
    _usage(ins, "historia_status", "2026-12-10T15:00:00+00:00", entidade="historia", entidade_id="300",
           responsavel="Ana Souza", detalhes={"de": "aprovada", "para": "desaprovada", "versao": 6,
                                              "propostas_canceladas": 1})
    _usage(ins, "exclusao", "2026-12-10T15:05:00+00:00", entidade="documento", entidade_id="7", responsavel="Fulano",
           detalhes={"status": "concluido", "tamanho_bytes": 10, "total_paginas": 2, "historias_com_evidencia": 1})
    _usage(ins, "exclusao", "2026-12-10T15:06:00+00:00", project=20, entidade="audio", entidade_id="9",
           responsavel="Bia")  # outro projeto: não entra
    conn.commit()
    conn.close()
    return db


def _report(db_path: Path, tmp_path: Path, with_content: bool = False) -> Path:
    [folder] = rel.generate(db_path, "ana@exemplo.com", "P1", tmp_path / "out", project_id=10,
                            with_content=with_content)
    return folder


def test_operations_status_changes_and_deletions(rich_db, tmp_path):
    folder = _report(rich_db, tmp_path)
    ops = _read(folder / "operacoes.csv")
    assert [o["operacao"] for o in ops] == ["Aprovar HU", "Avaliar HU (QUS)", "Gerar critérios (uma HU)",
                                            "Gerar histórias (job)", "/api/v1/rota/{x}/nova"]
    failed = ops[1]
    assert (failed["status_http"], failed["sucesso"], failed["duracao_s"], failed["codigo_erro"]) == (
        "502", "0", "30.5", "servico_externo")
    assert failed["modelo"] == "qwen3.8:27b" and json.loads(failed["versoes_prompt"])["AVALIACAO_QUS_CONJUNTO"] == "1.0"
    assert (failed["historia"], failed["responsavel"], failed["dia"]) == ("US-300", "P1", "2026-12-09")
    assert ops[3]["job_id"] == "j1" and ops[0]["sucesso"] == "1"

    events = {e["evento"]: e for e in _read(folder / "eventos.csv")}
    assert events["historia_desaprovada"]["detalhe"].startswith("aprovada→desaprovada")
    assert events["historia_aprovada"]["historia"] == "US-300"
    assert "falha:Avaliar HU (QUS)" in events and "operacao_llm:Gerar critérios (uma HU)" in events
    assert events["exclusao:documento"]["responsavel"] == "outro"
    assert not any(e.startswith(("falha:Aprovar", "operacao_llm:Aprovar", "operacao_llm:Gerar histórias"))
                   for e in events)  # sem duplicar o que já aparece por outra tabela

    story = next(h for h in _read(folder / "historias.csv") if h["historia"] == "US-300")
    assert (story["n_aprovacoes"], story["n_desaprovacoes"], story["desaprovada_alguma_vez"]) == ("1", "1", "1")
    [deleted] = _read(folder / "exclusoes.csv")
    assert (deleted["entidade"], deleted["entidade_id"], deleted["responsavel"]) == ("documento", "7", "outro")
    assert json.loads(deleted["detalhes"])["historias_com_evidencia"] == 1

    job = next(j for j in _read(folder / "jobs.csv") if j["job_id"] == "j2")
    assert job["modelo"] == "qwen3.8:27b" and json.loads(job["versoes_prompt"]) == {"GERACAO_CRITERIOS_ACEITACAO": "1.1"}

    summary = {r["indicador"]: r["valor"] for r in _read(folder / "resumo.csv")}
    assert (summary["aprovacoes_hu"], summary["desaprovacoes_hu"]) == ("1", "1")
    assert json.loads(summary["exclusoes_por_entidade"]) == {"documento": 1}
    assert summary["falhas_operacao:Avaliar HU (QUS)"] == "1"
    assert summary["duracao_s_operacao:Gerar critérios (uma HU)"].startswith("n=1; média=45.000")
    assert "duracao_s_operacao:Gerar histórias (job)" not in summary  # 202: o tempo do job está em jobs.csv
    assert summary["modelos"] == "qwen3.8:27b" and "GERACAO_CRITERIOS_ACEITACAO=1.1" in summary["versoes_prompt"]

    meta = json.loads((folder / "metadados.json").read_text(encoding="utf-8"))
    assert meta["modelos"] == ["qwen3.8:27b"] and "AVALIACAO_QUS_CONJUNTO=1.0" in meta["versoes_prompt"]
    assert "commit_backend" in meta and meta["registro_de_uso_disponivel"] is True
    assert not any("tempo de processamento" in limit for limit in meta["limites"])


def test_new_tables_are_anonymized_and_without_content(rich_db, tmp_path):
    folder = _report(rich_db, tmp_path)
    text = "".join(p.read_text(encoding="utf-8-sig") for p in folder.iterdir())
    assert "SECRET" not in text and "Ana Souza" not in text and "Fulano" not in text and "Bia" not in text
    assert "antes" not in _read(folder / "intervencoes.csv")[0]


def interventions(folder: Path) -> list[tuple]:
    return [(i["historia"], i["versao_de"], i["versao_para"], i["alvo"], i["campo"], i["acao"])
            for i in _read(folder / "intervencoes.csv")]


def test_interventions_compare_manual_versions_and_adjusted_proposals(rich_db, tmp_path):
    folder = _report(rich_db, tmp_path)
    assert interventions(folder) == [
        ("US-300", "1", "2", "historia", "beneficio", "alterado"),
        ("US-300", "1", "2", "historia", "historia", "alterado"),
        ("US-300", "1", "2", "criterio", "CA01", "alterado"),
        ("US-300", "1", "2", "criterio", "CA03", "adicionado"),
        ("US-300", "1", "2", "criterio", "CA02", "removido"),
        ("US-300", "proposta_ia", "3", "historia", "funcionalidade", "alterado"),
        ("US-300", "proposta_ia", "3", "historia", "historia", "alterado"),
        ("US-300", "", "5", "", "", "ajuste_sem_original"),  # versões 4 e 6 (IA sem ajuste) não entram
        ("US-301", "", "1", "historia", "", "criada"),
    ]
    rows = _read(folder / "intervencoes.csv")
    assert rows[0]["participante"] == "P1" and rows[0]["origem_alteracao"] == "edicao_manual"
    assert rows[5]["sugestao_id"] == "500" and rows[5]["sugestao_tipo"] == "modificacao"
    assert rows[0]["categoria"] == "" and rows[0]["nota_pesquisador"] == ""
    assert int(rows[0]["n_caracteres_depois"]) > int(rows[0]["n_caracteres_antes"]) > 0

    summary = {r["indicador"]: r["valor"] for r in _read(folder / "resumo.csv")}
    assert json.loads(summary["intervencoes_por_acao"]) == {
        "alterado": 5, "adicionado": 1, "removido": 1, "ajuste_sem_original": 1, "criada": 1}
    assert json.loads(summary["intervencoes_por_campo"])["historia"] == 2
    assert json.loads(summary["intervencoes_por_origem"])["sugestao_ia_editada"] == 3
    assert summary["historias_com_intervencao"] == "2"


def test_interventions_with_content_show_before_and_after(rich_db, tmp_path):
    rows = _read(_report(rich_db, tmp_path, with_content=True) / "intervencoes.csv")
    assert (rows[0]["antes"], rows[0]["depois"]) == ("acompanhar notas", "acompanhar o desempenho SECRETO")
    assert rows[5]["antes"] == "emitir o boletim em PDF SECRETO" and rows[5]["depois"].endswith("PDF e CSV SECRETO")
    assert rows[0]["observacao_versao"] == "obs SECRETA"


def test_database_without_usage_table_still_generates_the_report(rich_db, tmp_path):
    conn = sqlite3.connect(rich_db)
    conn.execute("DROP TABLE eventos_uso")
    conn.commit()
    conn.close()
    folder = _report(rich_db, tmp_path)
    assert _read(folder / "operacoes.csv") == [] and _read(folder / "exclusoes.csv") == []
    assert (folder / "operacoes.csv").read_text(encoding="utf-8-sig").startswith("data_hora,dia,operacao")
    story = next(h for h in _read(folder / "historias.csv") if h["historia"] == "US-300")
    assert (story["n_aprovacoes"], story["desaprovada_alguma_vez"]) == ("0", "1")  # status atual ainda conta
    assert json.loads((folder / "metadados.json").read_text(encoding="utf-8"))["registro_de_uso_disponivel"] is False


def test_database_without_original_proposal_column(rich_db, tmp_path):
    conn = sqlite3.connect(rich_db)
    columns = [r[1] for r in conn.execute("PRAGMA table_info(sugestoes_atualizacao)")
               if r[1] != "conteudo_proposto_original"]
    conn.executescript(f"""
        CREATE TABLE sugestoes_antiga AS SELECT {', '.join(columns)} FROM sugestoes_atualizacao;
        DROP TABLE sugestoes_atualizacao;
        ALTER TABLE sugestoes_antiga RENAME TO sugestoes_atualizacao;
    """)
    conn.close()
    actions = [(v_to, action) for _, _, v_to, _, _, action in interventions(_report(rich_db, tmp_path))]
    assert ("3", "ajuste_sem_original") in actions and ("5", "ajuste_sem_original") in actions
