"""Relatório de uso por projeto de um usuário, para o estudo de caso (Instrumento 1 — registros de uso).

    python -m app.workers.relatorio_uso --email ana@exemplo.com --codigo P1 [--projeto 3] [--saida relatorios]
                                        [--com-conteudo] [--db data/reqscriba.db]

Lê só o SQLite. Antes de ler, tira uma cópia consistente do banco (API de backup do sqlite3), então pode rodar com
a API no ar. Para cada projeto do usuário (ou só o de ``--projeto``) cria uma pasta com CSVs:

- ``eventos.csv``: linha do tempo única (fontes, jobs, versões, critérios, decisões, auditorias, avaliações, status
  das HU, exclusões e as requisições que não aparecem em outra tabela: falhas e operações síncronas com LLM);
- ``resumo_por_dia.csv``: contagem de eventos por dia (horário de Brasília) e tipo de evento;
- ``resumo.csv``: totais do projeto (histórias, versões manuais, propostas por decisão, tempos de processamento,
  tempo e falhas das operações, aprovações, exclusões, intervenções, modelos e versões de prompt);
- ``operacoes.csv``: cada requisição de escrita (POST, PATCH, DELETE) com status, duração, modelo e prompts;
- ``intervencoes.csv``: uma linha por mudança feita pelo participante (antes × depois), para classificar;
- ``exclusoes.csv``: o que foi excluído, sem conteúdo;
- uma tabela por entidade: ``jobs``, ``fontes``, ``historias``, ``versoes``, ``criterios``, ``sugestoes``,
  ``auditorias``, ``revisoes_auditoria``, ``avaliacoes``, ``analises``, ``perguntas``;
- ``metadados.json``: quando e como o relatório foi gerado, modelos, versões de prompt, commit e o que ele não cobre.

Anonimização: o nome do usuário vira o código (``--codigo``), "sistema" fica como está e qualquer outro nome vira
"outro". O projeto é identificado pela ordem de criação (projeto1, projeto2...), não pelo título. Por padrão não sai
nenhum conteúdo (títulos, textos das histórias e critérios, nomes de arquivo, motivos e observações); ``--com-conteudo``
inclui esses campos, para escolher exemplos de artefatos — trate esses arquivos como confidenciais.

Só usa ``sqlite3`` e a biblioteca padrão (não importa FastAPI nem os serviços). Banco anterior ao registro de uso
(sem ``eventos_uso`` ou sem ``conteudo_proposto_original``) gera o relatório normalmente, com as tabelas novas vazias.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
SYSTEM_AUTHOR = "sistema"
LIMITS = [
    "Leituras não são gravadas: consulta às evidências, rastreabilidade e navegação não aparecem.",
    "O motivo das edições manuais não é obrigatório nem gravado; só rejeições e cancelamentos de propostas têm "
    "motivo, e a interface não o pede ao rejeitar, então motivo_decisao quase sempre vem vazio.",
    "Projetos excluídos não geram relatório: o evento da exclusão fica em eventos_uso, mas o projeto some de projetos.",
    "Atividade anterior ao registro de uso (banco sem eventos_uso) não tem operações, histórico de aprovação nem "
    "exclusões; proposta ajustada antes da preservação do original aparece como ajuste_sem_original.",
    "Requisições que não chegam à API (falha de rede no navegador) não aparecem.",
]

API_PREFIX = re.compile(r"^/api/v\d+")
# (método, molde da rota sem o prefixo /api/v1) → nome legível da operação
OPERATIONS = {
    ("POST", "/projetos"): "Criar projeto",
    ("PATCH", "/projetos/{projeto_id}"): "Editar projeto",
    ("DELETE", "/projetos/{projeto_id}"): "Excluir projeto",
    ("POST", "/projetos/{projeto_id}/audios"): "Enviar áudio",
    ("POST", "/audios/{audio_id}/reprocessar"): "Reprocessar áudio",
    ("PATCH", "/audios/{audio_id}/segmentos/{segmento_id}"): "Corrigir segmento da transcrição",
    ("DELETE", "/audios/{audio_id}"): "Excluir áudio",
    ("POST", "/projetos/{projeto_id}/documentos"): "Enviar documento",
    ("POST", "/documentos/{documento_id}/reprocessar"): "Reprocessar documento",
    ("DELETE", "/documentos/{documento_id}"): "Excluir documento",
    ("POST", "/projetos/{projeto_id}/analises/gerar"): "Analisar fontes (job)",
    ("POST", "/projetos/{projeto_id}/analises"): "Criar análise manual",
    ("PATCH", "/analises/{analise_id}"): "Editar ou aprovar análise",
    ("DELETE", "/analises/{analise_id}"): "Excluir análise",
    ("POST", "/analises/{analise_id}/itens"): "Adicionar item à análise",
    ("PATCH", "/analises/{analise_id}/itens/{item_id}"): "Editar item da análise",
    ("DELETE", "/analises/{analise_id}/itens/{item_id}"): "Excluir item da análise",
    ("POST", "/projetos/{projeto_id}/historias/gerar"): "Gerar histórias (job)",
    ("POST", "/projetos/{projeto_id}/historias"): "Criar HU manual",
    ("PATCH", "/historias/{historia_id}"): "Editar HU",
    ("POST", "/historias/{historia_id}/aplicar-reescrita"): "Aplicar reescrita QUS",
    ("POST", "/historias/{historia_id}/criterios/gerar"): "Gerar critérios (uma HU)",
    ("POST", "/historias/{historia_id}/criterios/{criterio_id}/confirmar"): "Confirmar critério",
    ("POST", "/projetos/{projeto_id}/criterios/gerar"): "Gerar critérios em lote (job)",
    ("POST", "/historias/{historia_id}/aprovar"): "Aprovar HU",
    ("POST", "/historias/{historia_id}/desaprovar"): "Desaprovar HU",
    ("POST", "/historias/{historia_id}/auditoria-evidencias"): "Auditar evidências (uma HU)",
    ("POST", "/auditorias-evidencias/{auditoria_id}/revisoes"): "Revisar item da auditoria",
    ("POST", "/projetos/{projeto_id}/auditoria-evidencias"): "Auditar evidências em lote (job)",
    ("POST", "/historias/{historia_id}/avaliar"): "Avaliar HU (QUS)",
    ("POST", "/projetos/{projeto_id}/historias/avaliar"): "Avaliar HUs em lote (job)",
    ("POST", "/historias/{historia_id}/perguntas/gerar"): "Gerar perguntas",
    ("PATCH", "/perguntas/{pergunta_id}"): "Editar pergunta",
    ("POST", "/perguntas/{pergunta_id}/aprovar"): "Aprovar pergunta",
    ("POST", "/perguntas/{pergunta_id}/rejeitar"): "Rejeitar pergunta",
    ("POST", "/perguntas/{pergunta_id}/responder"): "Responder pergunta",
    ("POST", "/projetos/{projeto_id}/atualizacoes/analisar"): "Analisar novas fontes (job)",
    ("PATCH", "/sugestoes-atualizacao/{sugestao_id}"): "Editar proposta",
    ("POST", "/sugestoes-atualizacao/{sugestao_id}/aprovar"): "Aprovar proposta",
    ("POST", "/sugestoes-atualizacao/{sugestao_id}/rejeitar"): "Rejeitar proposta",
    ("POST", "/sugestoes-atualizacao/{sugestao_id}/cancelar"): "Cancelar proposta",
}

# Intervenções do participante (item 5): campos da HU (CONTENT_FIELDS de services/versioning.py, sem os critérios)
STORY_FIELDS = ("titulo", "perfil", "funcionalidade", "beneficio", "historia")
CRITERION_TEXT_FIELDS = ("titulo", "criterio", "dado", "quando", "entao")
MANUAL_CREATION, EDITED_SUGGESTION = "criacao_manual", "sugestao_ia_editada"


# -- Utilidades -------------------------------------------------------------------------------------------------
def _json(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def local_time(value: str | None) -> str:
    moment = _parse_time(value)
    return moment.astimezone(BRASILIA).strftime("%Y-%m-%d %H:%M:%S") if moment else ""


def local_day(value: str | None) -> str:
    moment = _parse_time(value)
    return moment.astimezone(BRASILIA).strftime("%Y-%m-%d") if moment else ""


def seconds_between(start: str | None, end: str | None) -> float | None:
    a, b = _parse_time(start), _parse_time(end)
    return round((b - a).total_seconds(), 1) if a and b else None


def compact(value: Any) -> str:
    """Texto sem diferença de espaços e quebras de linha (mudança só de espaço não conta como intervenção)."""
    return " ".join(str(value).split()) if value not in (None, "") else ""


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if value not in (None, {}, []) else ""


def snapshot(db_path: Path, target: Path) -> None:
    """Cópia consistente do banco, mesmo com a API escrevendo nele."""
    source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()


def backend_commit() -> str | None:
    """Commit do backend (``git rev-parse --short HEAD``) quando o script roda dentro do repositório."""
    try:
        result = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).resolve().parent,
                                capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout.strip() or None) if result.returncode == 0 else None


class Anonymizer:
    def __init__(self, user_name: str, code: str) -> None:
        self.user_name, self.code = user_name, code

    def __call__(self, name: str | None) -> str:
        if not name:
            return ""
        if name == self.user_name:
            return self.code
        return SYSTEM_AUTHOR if name == SYSTEM_AUTHOR else "outro"


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:  # BOM: abre certo no Excel
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def operation_name(method: str, route: str | None) -> str:
    template = API_PREFIX.sub("", route or "")
    return OPERATIONS.get((method, template), route or "")


# -- Comparação de versões (item 5), coerente com StoryService.compare_versions -----------------------------------
def _criterion_key(item: dict) -> str:
    return str(item.get("codigo") or item.get("id") or "")


def _criterion_text(item: dict) -> str:
    return compact(item.get("criterio"))


def compare_criteria(old: list[dict], new: list[dict]) -> list[tuple[str, str, dict | None, dict | None]]:
    """(ação, código, antigo, novo). Critério com o mesmo texto é o mesmo, mesmo se o código mudou (os códigos
    CA01, CA02… seguem a posição); os demais são pareados pelo código: texto diferente é ``alterado``, só no novo
    é ``adicionado`` e só no antigo é ``removido``."""
    old = [c for c in old or [] if isinstance(c, dict)]
    new = [c for c in new or [] if isinstance(c, dict)]
    same_text = {_criterion_text(c) for c in old} & {_criterion_text(c) for c in new}
    old_left = {_criterion_key(c): c for c in old if _criterion_text(c) not in same_text}
    new_left = {_criterion_key(c): c for c in new if _criterion_text(c) not in same_text}
    changes = []
    for code, item in new_left.items():
        before = old_left.pop(code, None)
        if before is None:
            changes.append(("adicionado", code, None, item))
        elif any(compact(before.get(f)) != compact(item.get(f)) for f in CRITERION_TEXT_FIELDS):
            changes.append(("alterado", code, before, item))
    changes += [("removido", code, item, None) for code, item in old_left.items()]
    return changes


def compare_contents(old: dict, new: dict) -> list[dict]:
    """Diferenças entre dois snapshots de HU: um item por campo alterado e por critério adicionado, removido ou
    alterado. ``antes``/``depois`` são o texto (só saem no CSV com ``--com-conteudo``)."""
    rows = []
    for field in STORY_FIELDS:
        before, after = compact(old.get(field)), compact(new.get(field))
        if before != after:
            rows.append({"alvo": "historia", "campo": field, "acao": "alterado", "antes": before, "depois": after})
    for action, code, before, after in compare_criteria(old.get("criterios_aceitacao"), new.get("criterios_aceitacao")):
        rows.append({"alvo": "criterio", "campo": code, "acao": action,
                     "antes": _criterion_text(before) if before else "", "depois": _criterion_text(after) if after else ""})
    return rows


# -- Extração de um projeto ---------------------------------------------------------------------------------------
class ProjectReport:
    def __init__(self, conn: sqlite3.Connection, project_id: int, anon: Anonymizer, with_content: bool) -> None:
        self.conn, self.project_id, self.anon, self.content = conn, project_id, anon, with_content
        self.events: list[dict] = []
        self.story_codes: dict[int, str] = {
            r["id"]: r["codigo"] for r in self._rows("SELECT id, codigo FROM historias WHERE projeto_id = ?")
        }
        self.usage = self._usage_events()

    def _rows(self, sql: str, *extra: Any) -> list[sqlite3.Row]:
        return self.conn.execute(sql, (self.project_id, *extra)).fetchall()

    def _story_rows(self, table: str, order: str = "id") -> list[sqlite3.Row]:
        return self._rows(f"SELECT t.* FROM {table} t JOIN historias h ON h.id = t.historia_id "
                          f"WHERE h.projeto_id = ? ORDER BY t.{order}")

    def _has_table(self, name: str) -> bool:
        return bool(self.conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone())

    def _has_column(self, table: str, column: str) -> bool:
        return column in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}

    def _usage_events(self) -> list[dict]:
        """Eventos de ``eventos_uso`` do projeto (lista vazia em banco anterior ao registro de uso)."""
        if not self._has_table("eventos_uso"):
            return []
        return [{**dict(r), "detalhes": _json(r["detalhes"], {}) or {}}
                for r in self._rows("SELECT * FROM eventos_uso WHERE projeto_id = ? ORDER BY criado_em, id")]

    def _usage(self, kind: str) -> list[dict]:
        return [e for e in self.usage if e["tipo"] == kind]

    def _story_code(self, entity: str | None, entity_id: Any) -> str:
        if entity != "historia" or entity_id in (None, ""):
            return ""
        try:
            return self.story_codes.get(int(entity_id), "")
        except (TypeError, ValueError):
            return ""

    def _event(self, when: str | None, event: str, entity: str, entity_id: Any, story_id: int | None = None,
               detail: str = "", author: str = "") -> None:
        if not when:
            return
        self.events.append({
            "data_hora_utc": when, "data_hora": local_time(when), "dia": local_day(when), "evento": event,
            "entidade": entity, "entidade_id": entity_id, "historia": self.story_codes.get(story_id, "") if story_id else "",
            "detalhe": detail, "responsavel": author,
        })

    def _with(self, row: dict, **content: Any) -> dict:
        if self.content:
            row.update(content)
        return row

    # Cada método devolve (linhas, colunas) e registra os eventos da entidade.
    def jobs(self) -> tuple[list[dict], list[str]]:
        out = []
        for j in self._rows("SELECT * FROM jobs WHERE projeto_id = ? ORDER BY criado_em"):
            params, result = _json(j["parametros"], {}), _json(j["resultado"], {}) or {}
            stages = result.get("etapas") or []
            duration = result.get("duracao_total_s") or seconds_between(j["criado_em"], j["concluido_em"])
            author = self.anon(params.get("responsavel"))
            out.append({
                "job_id": j["id"], "tipo": j["tipo"], "status": j["status"], "responsavel": author,
                "criado_em": local_time(j["criado_em"]), "concluido_em": local_time(j["concluido_em"]),
                "duracao_s": duration, "n_audios": len(params.get("audio_ids") or []),
                "n_documentos": len(params.get("documento_ids") or []),
                "n_historias_entrada": len(params.get("historia_ids") or []),
                "n_historias_criadas": len(result.get("historias_criadas") or []),
                "total_resultado": result.get("total", ""),
                "n_falhas": len(result.get("lotes_com_erro") or result.get("falhas") or []),
                "por_categoria": json.dumps(result.get("por_categoria") or {}, ensure_ascii=False),
                "etapas": json.dumps({s.get("etapa"): {"status": s.get("status"), "duracao_s": s.get("duracao_s")}
                                      for s in stages}, ensure_ascii=False),
                "modelo": result.get("modelo") or "", "versoes_prompt": dumps(result.get("versoes_prompt")),
                "mensagem_erro": j["mensagem_erro"] or "",
            })
            self._event(j["criado_em"], f"job_iniciado:{j['tipo']}", "job", j["id"], author=author)
            if j["concluido_em"]:
                self._event(j["concluido_em"], f"job_{j['status']}:{j['tipo']}", "job", j["id"],
                            detail=f"{duration} s" if duration is not None else "", author=author)
        return out, ["job_id", "tipo", "status", "responsavel", "criado_em", "concluido_em", "duracao_s", "n_audios",
                     "n_documentos", "n_historias_entrada", "n_historias_criadas", "total_resultado", "n_falhas",
                     "por_categoria", "etapas", "modelo", "versoes_prompt", "mensagem_erro"]

    def sources(self) -> tuple[list[dict], list[str]]:
        out = []
        queries = (("audio", "SELECT *, duracao_segundos AS tamanho_fonte FROM audios WHERE projeto_id = ?"),
                   ("documento", "SELECT *, total_paginas AS tamanho_fonte FROM documentos WHERE projeto_id = ?"))
        for kind, sql in queries:
            for s in self._rows(sql):
                out.append(self._with({
                    "tipo": kind, "fonte_id": s["id"], "status": s["status"], "tamanho_bytes": s["tamanho_bytes"],
                    "duracao_s_ou_paginas": s["tamanho_fonte"] if s["tamanho_fonte"] is not None else "",
                    "enviada_em": local_time(s["criado_em"]), "processada_em": local_time(s["processado_em"]),
                    "processamento_s": seconds_between(s["criado_em"], s["processado_em"]),
                }, nome_arquivo=s["nome_arquivo"]))
                self._event(s["criado_em"], f"fonte_enviada:{kind}", kind, s["id"])
                if s["processado_em"]:
                    self._event(s["processado_em"], f"fonte_{s['status']}:{kind}", kind, s["id"])
        out.sort(key=lambda r: r["enviada_em"])
        return out, ["tipo", "fonte_id", "status", "tamanho_bytes", "duracao_s_ou_paginas", "enviada_em",
                     "processada_em", "processamento_s"] + (["nome_arquivo"] if self.content else [])

    def stories(self) -> tuple[list[dict], list[str]]:
        out = []
        counts = {name: Counter(r["historia_id"] for r in self._story_rows(table)) for name, table in
                  (("versoes", "versoes_historia"), ("evidencias", "evidencias"))}
        manual = Counter(r["historia_id"] for r in self._story_rows("versoes_historia") if r["tipo_alteracao"] == "manual")
        criteria = Counter(r["historia_id"] for r in self._story_rows("criterios_aceitacao") if r["status"] == "vigente")
        decisions = Counter((e["entidade_id"], e["detalhes"].get("para")) for e in self._usage("historia_status"))
        for h in self._rows("SELECT * FROM historias WHERE projeto_id = ? ORDER BY id"):
            rejected = decisions[(str(h["id"]), "desaprovada")]
            out.append(self._with({
                "historia": h["codigo"], "status": h["status"], "origem": h["origem"], "versao_atual": h["versao_atual"],
                "n_versoes": counts["versoes"][h["id"]], "n_versoes_manuais": manual[h["id"]],
                "n_criterios_vigentes": criteria[h["id"]], "n_evidencias": counts["evidencias"][h["id"]],
                "qualidade_porcentagem": h["qualidade_porcentagem"] if h["qualidade_porcentagem"] is not None else "",
                "qualidade_status": h["qualidade_status"] or "",
                "n_informacoes_ausentes": len(_json(h["informacoes_ausentes"], [])),
                "n_afirmacoes_sem_evidencia": len(_json(h["afirmacoes_sem_evidencia"], [])),
                "n_aprovacoes": decisions[(str(h["id"]), "aprovada")], "n_desaprovacoes": rejected,
                "desaprovada_alguma_vez": int(bool(rejected) or h["status"] == "desaprovada"),
                "criado_em": local_time(h["criado_em"]), "atualizado_em": local_time(h["atualizado_em"]),
            }, titulo=h["titulo"], texto=h["historia"]))
        return out, ["historia", "status", "origem", "versao_atual", "n_versoes", "n_versoes_manuais",
                     "n_criterios_vigentes", "n_evidencias", "qualidade_porcentagem", "qualidade_status",
                     "n_informacoes_ausentes", "n_afirmacoes_sem_evidencia", "n_aprovacoes", "n_desaprovacoes",
                     "desaprovada_alguma_vez", "criado_em", "atualizado_em"] + (
                     ["titulo", "texto"] if self.content else [])

    def versions(self) -> tuple[list[dict], list[str]]:
        out = []
        for v in self._story_rows("versoes_historia", "criado_em"):
            author = self.anon(v["responsavel"])
            content = _json(v["conteudo"], {})
            out.append(self._with({
                "historia": self.story_codes.get(v["historia_id"], ""), "versao": v["numero"],
                "tipo_alteracao": v["tipo_alteracao"], "origem_alteracao": v["origem_alteracao"],
                "status_historia": v["status_historia"] or "", "responsavel": author,
                "sugestao_id": v["sugestao_atualizacao_id"] or "", "n_evidencias": len(_json(v["evidencia_ids"], [])),
                "n_criterios": len(_json(v["criterio_ids"], [])), "n_fontes": len(_json(v["fontes"], [])),
                "criado_em": local_time(v["criado_em"]),
            }, texto=content.get("historia", "") if isinstance(content, dict) else "", observacao=v["observacao"] or ""))
            self._event(v["criado_em"], f"versao:{v['origem_alteracao']}", "versao", v["numero"], v["historia_id"],
                        detail=v["tipo_alteracao"], author=author)
        return out, ["historia", "versao", "tipo_alteracao", "origem_alteracao", "status_historia", "responsavel",
                     "sugestao_id", "n_evidencias", "n_criterios", "n_fontes", "criado_em"] + (
                     ["texto", "observacao"] if self.content else [])

    def criteria(self) -> tuple[list[dict], list[str]]:
        out = []
        for c in self._story_rows("criterios_aceitacao", "criado_em"):
            out.append(self._with({
                "historia": self.story_codes.get(c["historia_id"], ""), "criterio": c["codigo"], "origem": c["origem"],
                "versao_historia": c["versao_historia"], "status": c["status"],
                "substituido_na_versao": c["substituido_na_versao"] or "", "situacao": c["situacao"],
                "n_fontes": len(_json(c["fontes"], [])),
                "n_informacoes_ausentes": len(_json(c["informacoes_ausentes"], [])),
                "criado_em": local_time(c["criado_em"]),
            }, texto=c["criterio"]))
            self._event(c["criado_em"], f"criterio_criado:{c['origem']}", "criterio", c["id"], c["historia_id"])
        return out, ["historia", "criterio", "origem", "versao_historia", "status", "substituido_na_versao",
                     "situacao", "n_fontes", "n_informacoes_ausentes", "criado_em"] + (["texto"] if self.content else [])

    def suggestions(self) -> tuple[list[dict], list[str]]:
        out = []
        for s in self._rows("SELECT * FROM sugestoes_atualizacao WHERE projeto_id = ? ORDER BY criado_em"):
            author = self.anon(s["decidido_por"])
            out.append(self._with({
                "sugestao_id": s["id"], "historia": self.story_codes.get(s["historia_id"], "") if s["historia_id"] else "",
                "tipo": s["tipo"], "status": s["status"], "editada": s["editada"], "decidido_por": author,
                "criado_em": local_time(s["criado_em"]), "decidido_em": local_time(s["decidido_em"]),
                "tempo_ate_decisao_s": seconds_between(s["criado_em"], s["decidido_em"]),
                "versao_aplicada": s["versao_aplicada"] or "",
                "historia_criada": self.story_codes.get(s["historia_criada_id"], "") if s["historia_criada_id"] else "",
                "tem_motivo": int(bool(s["motivo_decisao"])), "n_evidencias": len(_json(s["evidencias"], [])),
            }, motivo_decisao=s["motivo_decisao"] or "", justificativa=s["justificativa"]))
            self._event(s["criado_em"], f"proposta_criada:{s['tipo']}", "sugestao", s["id"], s["historia_id"])
            if s["decidido_em"]:
                self._event(s["decidido_em"], f"proposta_{s['status']}:{s['tipo']}", "sugestao", s["id"],
                            s["historia_id"], detail="editada" if s["editada"] else "", author=author)
        return out, ["sugestao_id", "historia", "tipo", "status", "editada", "decidido_por", "criado_em",
                     "decidido_em", "tempo_ate_decisao_s", "versao_aplicada", "historia_criada", "tem_motivo",
                     "n_evidencias"] + (["motivo_decisao", "justificativa"] if self.content else [])

    def audits(self) -> tuple[list[dict], list[str], list[dict], list[str]]:
        audits, reviews = [], []
        for a in self._story_rows("auditorias_evidencia"):
            summary, revs = _json(a["resumo"], {}) or {}, _json(a["revisoes"], [])
            story = self.story_codes.get(a["historia_id"], "")
            audits.append({
                "auditoria_id": a["id"], "historia": story, "versao_historia": a["versao_historia"],
                "origem": a["origem"], "modelo": a["modelo"] or "", "versao_prompt": a["versao_prompt"] or "",
                "resumo": json.dumps(summary, ensure_ascii=False), "n_problemas_conjunto": len(_json(a["problemas_conjunto"], [])),
                "n_revisoes": len(revs), "n_confirma": sum(r.get("decisao") == "confirma" for r in revs),
                "n_contesta": sum(r.get("decisao") == "contesta" for r in revs), "criado_em": local_time(a["criado_em"]),
            })
            self._event(a["criado_em"], f"auditoria:{a['origem']}", "auditoria", a["id"], a["historia_id"])
            for r in revs:
                author = self.anon(r.get("responsavel"))
                reviews.append(self._with({
                    "auditoria_id": a["id"], "historia": story, "item": r.get("item", ""), "decisao": r.get("decisao", ""),
                    "responsavel": author, "data_hora": local_time(r.get("data_hora")),
                }, observacao=r.get("observacao") or ""))
                self._event(r.get("data_hora"), f"revisao_auditoria:{r.get('decisao')}", "auditoria", a["id"],
                            a["historia_id"], detail=r.get("item", ""), author=author)
        return (audits, ["auditoria_id", "historia", "versao_historia", "origem", "modelo", "versao_prompt", "resumo",
                         "n_problemas_conjunto", "n_revisoes", "n_confirma", "n_contesta", "criado_em"],
                reviews, ["auditoria_id", "historia", "item", "decisao", "responsavel", "data_hora"]
                + (["observacao"] if self.content else []))

    def evaluations(self) -> tuple[list[dict], list[str]]:
        out = []
        for e in self._story_rows("avaliacoes_qualidade"):
            out.append({
                "avaliacao_id": e["id"], "historia": self.story_codes.get(e["historia_id"], ""),
                "versao_historia": e["versao_historia"], "porcentagem": e["porcentagem"], "status": e["status"],
                "criterios_atendidos": e["criterios_atendidos"], "n_lacunas": len(_json(e["lacunas"], [])),
                "tem_reescrita": int(bool(e["reescrita_sugerida"])), "criado_em": local_time(e["criado_em"]),
            })
            self._event(e["criado_em"], "avaliacao_qualidade", "avaliacao", e["id"], e["historia_id"],
                        detail=f"{e['porcentagem']}%")
        return out, ["avaliacao_id", "historia", "versao_historia", "porcentagem", "status", "criterios_atendidos",
                     "n_lacunas", "tem_reescrita", "criado_em"]

    def analyses(self) -> tuple[list[dict], list[str]]:
        out = []
        for a in self._rows("SELECT * FROM analises WHERE projeto_id = ? ORDER BY id"):
            items = self.conn.execute("SELECT origem, editado FROM itens_analise WHERE analise_id = ?", (a["id"],)).fetchall()
            author = self.anon(a["revisada_por"])
            out.append({
                "analise_id": a["id"], "origem": a["origem"], "n_fontes": len(_json(a["fontes"], [])),
                "n_itens": len(items), "n_itens_manuais": sum(i["origem"] == "manual" for i in items),
                "n_itens_editados": sum(bool(i["editado"]) for i in items), "revisada": a["revisada"],
                "revisada_por": author, "criado_em": local_time(a["criado_em"]),
                "revisada_em": local_time(a["revisada_em"]),
            })
            self._event(a["criado_em"], f"analise_criada:{a['origem']}", "analise", a["id"])
            if a["revisada_em"]:
                self._event(a["revisada_em"], "analise_revisada", "analise", a["id"], author=author)
        return out, ["analise_id", "origem", "n_fontes", "n_itens", "n_itens_manuais", "n_itens_editados",
                     "revisada", "revisada_por", "criado_em", "revisada_em"]

    def questions(self) -> tuple[list[dict], list[str]]:
        out = []
        for q in self._rows("SELECT * FROM perguntas_followup WHERE projeto_id = ? ORDER BY id"):
            out.append(self._with({
                "pergunta_id": q["id"], "historia": self.story_codes.get(q["historia_id"], ""),
                "tipo_defeito": q["tipo_defeito"], "status": q["status"], "editada": q["editada"],
                "tipo_fonte_resposta": q["resposta_tipo_fonte"] or "", "criado_em": local_time(q["criado_em"]),
                "respondida_em": local_time(q["respondida_em"]),
            }, pergunta=q["pergunta"], resposta=q["resposta"] or ""))
            self._event(q["criado_em"], "pergunta_gerada", "pergunta", q["id"], q["historia_id"])
            if q["respondida_em"]:
                self._event(q["respondida_em"], "pergunta_respondida", "pergunta", q["id"], q["historia_id"])
        return out, ["pergunta_id", "historia", "tipo_defeito", "status", "editada", "tipo_fonte_resposta",
                     "criado_em", "respondida_em"] + (["pergunta", "resposta"] if self.content else [])

    # -- Registro de uso (eventos_uso) --------------------------------------------------------------------------
    def operations(self) -> tuple[list[dict], list[str]]:
        """Requisições de escrita. No ``eventos.csv`` entram só as que não aparecem por outra tabela: as falhas e as
        operações síncronas com LLM (as demais já viram versão, decisão, fonte, job...)."""
        out = []
        for e in self._usage("requisicao"):
            details, status = e["detalhes"], e["status_http"] or 0
            name = operation_name(e["metodo"], e["rota"])
            author = self.anon(e["responsavel"])
            duration = round(e["duracao_ms"] / 1000, 3) if e["duracao_ms"] is not None else None
            out.append({
                "data_hora": local_time(e["criado_em"]), "dia": local_day(e["criado_em"]), "operacao": name,
                "metodo": e["metodo"], "rota": e["rota"], "entidade": e["entidade"] or "",
                "entidade_id": e["entidade_id"] or "", "historia": self._story_code(e["entidade"], e["entidade_id"]),
                "status_http": status, "sucesso": int(status < 400), "duracao_s": duration,
                "modelo": details.get("modelo") or "", "versoes_prompt": dumps(details.get("versoes_prompt")),
                "job_id": details.get("job_id") or "", "codigo_erro": details.get("codigo") or "",
                "responsavel": author,
            })
            llm = "versoes_prompt" in details and status != 202
            if status >= 400 or llm:
                self.events.append({
                    "data_hora_utc": e["criado_em"], "data_hora": local_time(e["criado_em"]),
                    "dia": local_day(e["criado_em"]), "evento": f"{'falha' if status >= 400 else 'operacao_llm'}:{name}",
                    "entidade": e["entidade"] or "", "entidade_id": e["entidade_id"] or "",
                    "historia": self._story_code(e["entidade"], e["entidade_id"]),
                    "detalhe": f"HTTP {status} · {duration} s" + (f" · {details['codigo']}" if details.get("codigo") else ""),
                    "responsavel": author,
                })
        return out, ["data_hora", "dia", "operacao", "metodo", "rota", "entidade", "entidade_id", "historia",
                     "status_http", "sucesso", "duracao_s", "modelo", "versoes_prompt", "job_id", "codigo_erro",
                     "responsavel"]

    def status_changes(self) -> None:
        for e in self._usage("historia_status"):
            d = e["detalhes"]
            self.events.append({
                "data_hora_utc": e["criado_em"], "data_hora": local_time(e["criado_em"]), "dia": local_day(e["criado_em"]),
                "evento": f"historia_{d.get('para')}", "entidade": "historia", "entidade_id": e["entidade_id"] or "",
                "historia": self._story_code("historia", e["entidade_id"]),
                "detalhe": f"{d.get('de')}→{d.get('para')}" + (
                    f" · {d['propostas_canceladas']} proposta(s) cancelada(s)" if d.get("propostas_canceladas") else ""),
                "responsavel": self.anon(e["responsavel"]),
            })

    def deletions(self) -> tuple[list[dict], list[str]]:
        out = []
        for e in self._usage("exclusao"):
            author = self.anon(e["responsavel"])
            row = {"data_hora": local_time(e["criado_em"]), "dia": local_day(e["criado_em"]),
                   "entidade": e["entidade"] or "", "entidade_id": e["entidade_id"] or "",
                   "detalhes": json.dumps(e["detalhes"], ensure_ascii=False, sort_keys=True), "responsavel": author}
            out.append(row)
            self.events.append({**row, "data_hora_utc": e["criado_em"], "evento": f"exclusao:{e['entidade']}",
                                "historia": "", "detalhe": row["detalhes"]})
        return out, ["data_hora", "dia", "entidade", "entidade_id", "detalhes", "responsavel"]

    # -- Intervenções do participante (item 5) ------------------------------------------------------------------
    def interventions(self) -> tuple[list[dict], list[str]]:
        """Versões manuais (contra a versão anterior da HU) e propostas da IA ajustadas antes de aprovar (o que a
        IA propôs contra o que foi aplicado). Versões da IA aceitas sem ajuste não entram."""
        has_original = self._has_column("sugestoes_atualizacao", "conteudo_proposto_original")
        suggestions = {s["id"]: s for s in self._rows(
            f"SELECT id, tipo, {'conteudo_proposto_original' if has_original else 'NULL'} AS original "
            "FROM sugestoes_atualizacao WHERE projeto_id = ?")}
        out, previous = [], {}
        for v in self._story_rows("versoes_historia", "historia_id, t.numero"):
            content = _json(v["conteudo"], {}) or {}
            before = previous.get(v["historia_id"])
            previous[v["historia_id"]] = (v["numero"], content)
            if v["tipo_alteracao"] == "manual":
                rows = self._manual_rows(v, content, before)
            elif v["origem_alteracao"] == EDITED_SUGGESTION:
                rows = self._adjusted_rows(v, content, suggestions.get(v["sugestao_atualizacao_id"]))
            else:
                continue
            out += rows
        columns = ["participante", "dia", "data_hora", "historia", "versao_de", "versao_para", "origem_alteracao",
                   "sugestao_id", "sugestao_tipo", "alvo", "campo", "acao", "n_caracteres_antes", "n_caracteres_depois",
                   "categoria", "nota_pesquisador"]
        return out, columns + (["antes", "depois", "observacao_versao"] if self.content else [])

    def _intervention(self, v: sqlite3.Row, version_from: Any, change: dict, suggestion: sqlite3.Row | None) -> dict:
        return self._with({
            "participante": self.anon(v["responsavel"]), "dia": local_day(v["criado_em"]),
            "data_hora": local_time(v["criado_em"]), "historia": self.story_codes.get(v["historia_id"], ""),
            "versao_de": version_from, "versao_para": v["numero"], "origem_alteracao": v["origem_alteracao"],
            "sugestao_id": v["sugestao_atualizacao_id"] or "", "sugestao_tipo": suggestion["tipo"] if suggestion else "",
            "alvo": change.get("alvo", ""), "campo": change.get("campo", ""), "acao": change["acao"],
            "n_caracteres_antes": len(change.get("antes") or ""), "n_caracteres_depois": len(change.get("depois") or ""),
            "categoria": "", "nota_pesquisador": "",
        }, antes=change.get("antes") or "", depois=change.get("depois") or "", observacao_versao=v["observacao"] or "")

    def _manual_rows(self, v: sqlite3.Row, content: dict, before: tuple[int, dict] | None) -> list[dict]:
        if v["origem_alteracao"] == MANUAL_CREATION or before is None:
            change = {"alvo": "historia", "acao": "criada", "depois": compact(content.get("historia"))}
            return [self._intervention(v, "", change, None)]
        return [self._intervention(v, before[0], change, None) for change in compare_contents(before[1], content)]

    def _adjusted_rows(self, v: sqlite3.Row, content: dict, suggestion: sqlite3.Row | None) -> list[dict]:
        original = _json(suggestion["original"], None) if suggestion else None
        if not isinstance(original, dict):  # dado anterior à preservação do original
            return [self._intervention(v, "", {"acao": "ajuste_sem_original"}, suggestion)]
        return [self._intervention(v, "proposta_ia", change, suggestion) for change in compare_contents(original, content)]

    # -- Escrita ---------------------------------------------------------------------------------------------------
    def write(self, folder: Path) -> dict:
        folder.mkdir(parents=True, exist_ok=True)
        tables: dict[str, list[dict]] = {}
        for name, method in (("jobs", self.jobs), ("fontes", self.sources), ("historias", self.stories),
                             ("versoes", self.versions), ("criterios", self.criteria), ("sugestoes", self.suggestions),
                             ("avaliacoes", self.evaluations), ("analises", self.analyses), ("perguntas", self.questions),
                             ("operacoes", self.operations), ("exclusoes", self.deletions),
                             ("intervencoes", self.interventions)):
            rows, columns = method()
            write_csv(folder / f"{name}.csv", rows, columns)
            tables[name] = rows
        audits, audit_cols, reviews, review_cols = self.audits()
        write_csv(folder / "auditorias.csv", audits, audit_cols)
        write_csv(folder / "revisoes_auditoria.csv", reviews, review_cols)
        tables["auditorias"], tables["revisoes_auditoria"] = audits, reviews
        self.status_changes()

        self.events.sort(key=lambda e: e["data_hora_utc"])
        write_csv(folder / "eventos.csv", self.events,
                  ["data_hora", "dia", "evento", "entidade", "entidade_id", "historia", "detalhe", "responsavel"])
        per_day = Counter((e["dia"], e["evento"]) for e in self.events)
        write_csv(folder / "resumo_por_dia.csv",
                  [{"dia": d, "evento": ev, "quantidade": n} for (d, ev), n in sorted(per_day.items())],
                  ["dia", "evento", "quantidade"])
        summary = summarize(tables, self.events, self._usage("historia_status"))
        write_csv(folder / "resumo.csv", [{"indicador": k, "valor": v} for k, v in summary.items()],
                  ["indicador", "valor"])
        return summary


def _stats(values: Iterable[float | None], digits: int = 1) -> str:
    clean = sorted(v for v in values if isinstance(v, (int, float)))
    if not clean:
        return ""
    mid = len(clean) // 2
    median = clean[mid] if len(clean) % 2 else (clean[mid - 1] + clean[mid]) / 2
    f = f".{digits}f"
    return (f"n={len(clean)}; média={sum(clean) / len(clean):{f}}; mediana={median:{f}}; "
            f"mín={clean[0]:{f}}; máx={clean[-1]:{f}}")


def models_and_prompts(tables: dict[str, list[dict]]) -> tuple[list[str], list[str]]:
    """Modelos e versões de prompt (``TAREFA=versao``) distintos usados nos jobs e nas operações com LLM."""
    rows = tables["jobs"] + tables["operacoes"]
    models = sorted({r["modelo"] for r in rows if r.get("modelo")})
    prompts = sorted({f"{k}={v}" for r in rows for k, v in (_json(r.get("versoes_prompt"), {}) or {}).items()})
    return models, prompts


def _counter(values: Iterable[Any]) -> str:
    return json.dumps(Counter(values), ensure_ascii=False)


def summarize(tables: dict[str, list[dict]], events: list[dict], status_events: list[dict]) -> dict[str, Any]:
    stories, versions, suggestions = tables["historias"], tables["versoes"], tables["sugestoes"]
    interventions, operations = tables["intervencoes"], tables["operacoes"]
    summary: dict[str, Any] = {
        "dias_com_atividade": len({e["dia"] for e in events}),
        "primeiro_evento": events[0]["data_hora"] if events else "",
        "ultimo_evento": events[-1]["data_hora"] if events else "",
        "fontes_audio": sum(s["tipo"] == "audio" for s in tables["fontes"]),
        "fontes_documento": sum(s["tipo"] == "documento" for s in tables["fontes"]),
        "historias_total": len(stories),
        "historias_por_origem": _counter(s["origem"] for s in stories),
        "historias_por_status": _counter(s["status"] for s in stories),
        "historias_com_edicao_manual": sum(s["n_versoes_manuais"] > 0 for s in stories),
        "versoes_total": len(versions),
        "versoes_por_origem": _counter(v["origem_alteracao"] for v in versions),
        "criterios_total": len(tables["criterios"]),
        "criterios_por_origem": _counter(c["origem"] for c in tables["criterios"]),
        "criterios_substituidos": sum(c["status"] == "substituido" for c in tables["criterios"]),
        "propostas_total": len(suggestions),
        "propostas_por_tipo": _counter(s["tipo"] for s in suggestions),
        "propostas_por_status": _counter(s["status"] for s in suggestions),
        "propostas_editadas_antes_de_aprovar": sum(s["editada"] and s["status"] == "aprovada" for s in suggestions),
        "tempo_ate_decisao_proposta_s": _stats(s["tempo_ate_decisao_s"] for s in suggestions),
        "auditorias_total": len(tables["auditorias"]),
        "revisoes_auditoria": _counter(r["decisao"] for r in tables["revisoes_auditoria"]),
        "avaliacoes_qualidade": len(tables["avaliacoes"]),
        "perguntas_followup": len(tables["perguntas"]),
        "aprovacoes_hu": sum(e["detalhes"].get("para") == "aprovada" for e in status_events),
        "desaprovacoes_hu": sum(e["detalhes"].get("para") == "desaprovada" for e in status_events),
        "exclusoes_por_entidade": _counter(d["entidade"] for d in tables["exclusoes"]),
        "operacoes_total": len(operations),
        "operacoes_com_falha": sum(not o["sucesso"] for o in operations),
        "intervencoes_total": len(interventions),
        "intervencoes_por_acao": _counter(i["acao"] for i in interventions),
        "intervencoes_por_campo": _counter(i["campo"] for i in interventions if i["campo"]),
        "intervencoes_por_origem": _counter(i["origem_alteracao"] for i in interventions),
        "historias_com_intervencao": len({i["historia"] for i in interventions}),
    }
    jobs_by_type: dict[str, list[dict]] = {}
    for j in tables["jobs"]:
        jobs_by_type.setdefault(j["tipo"], []).append(j)
    for kind, jobs in sorted(jobs_by_type.items()):
        summary[f"jobs:{kind}"] = _counter(j["status"] for j in jobs)
        summary[f"duracao_s:{kind}"] = _stats(j["duracao_s"] for j in jobs if j["status"] == "concluido")
    by_operation: dict[str, list[dict]] = {}
    for o in operations:
        if o["status_http"] != 202:  # 202: só o agendamento de um job (o tempo dele está em jobs.csv)
            by_operation.setdefault(o["operacao"], []).append(o)
    for name, rows in sorted(by_operation.items()):
        summary[f"duracao_s_operacao:{name}"] = _stats((o["duracao_s"] for o in rows if o["sucesso"]), digits=3)
        summary[f"falhas_operacao:{name}"] = sum(not o["sucesso"] for o in rows)
    models, prompts = models_and_prompts(tables)
    summary["modelos"] = "; ".join(models)
    summary["versoes_prompt"] = "; ".join(prompts)
    return summary


# -- CLI --------------------------------------------------------------------------------------------------------
def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Relatório de uso por projeto de um usuário (estudo de caso).")
    parser.add_argument("--email", required=True, help="e-mail da conta do participante")
    parser.add_argument("--codigo", required=True, help="código anônimo do participante (ex.: P1)")
    parser.add_argument("--projeto", type=int, help="id de um projeto do usuário (padrão: todos os projetos dele)")
    parser.add_argument("--saida", type=Path, default=Path("relatorios"), help="pasta de saída (padrão: relatorios)")
    parser.add_argument("--db", type=Path, help="caminho do SQLite (padrão: $REQSCRIBA_DATA_DIR/reqscriba.db)")
    parser.add_argument("--com-conteudo", action="store_true",
                        help="inclui textos, títulos, nomes de arquivo e motivos (confidencial)")
    return parser.parse_args(argv)


def _default_db() -> Path:
    try:
        from app.core.config import Settings
        return Settings().db_path
    except Exception:  # noqa: BLE001 - o script também roda sem as dependências da API
        return Path("data/reqscriba.db")


def generate(db_path: Path, email: str, code: str, out_dir: Path, project_id: int | None = None,
             with_content: bool = False, now: datetime | None = None) -> list[Path]:
    if not db_path.exists():
        raise FileNotFoundError(f"Banco não encontrado: {db_path}")
    now = now or datetime.now(BRASILIA)
    stamp = now.astimezone(BRASILIA).strftime("%Y%m%d-%H%M%S")
    commit = backend_commit()
    folders = []
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "snapshot.db"
        snapshot(db_path, copy)
        conn = sqlite3.connect(copy)
        conn.row_factory = sqlite3.Row
        try:
            user = conn.execute("SELECT id, nome FROM usuarios WHERE email = ?", (email.strip().lower(),)).fetchone()
            if not user:
                raise LookupError(f"Nenhuma conta com o e-mail {email}.")
            projects = conn.execute("SELECT id FROM projetos WHERE usuario_id = ? ORDER BY id", (user["id"],)).fetchall()
            numbers = {p["id"]: n for n, p in enumerate(projects, start=1)}
            if project_id is not None and project_id not in numbers:
                raise LookupError(f"O projeto {project_id} não existe ou não pertence a {email}.")
            anon = Anonymizer(user["nome"], code)
            for pid in ([project_id] if project_id is not None else list(numbers)):
                folder = out_dir / f"{code}_projeto{numbers[pid]}_{stamp}"
                report = ProjectReport(conn, pid, anon, with_content)
                summary = report.write(folder)
                meta = {
                    "participante": code, "projeto": f"projeto{numbers[pid]}", "gerado_em": now.isoformat(),
                    "fuso_das_datas": "America/Sao_Paulo (UTC-03:00)", "com_conteudo": with_content,
                    "commit_backend": commit, "registro_de_uso_disponivel": report._has_table("eventos_uso"),
                    "modelos": [m for m in summary["modelos"].split("; ") if m],
                    "versoes_prompt": [p for p in summary["versoes_prompt"].split("; ") if p],
                    "indicadores": summary, "limites": LIMITS,
                }
                (folder / "metadados.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                folders.append(folder)
        finally:
            conn.close()
    return folders


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    try:
        folders = generate(args.db or _default_db(), args.email, args.codigo, args.saida, args.projeto,
                           args.com_conteudo)
    except (FileNotFoundError, LookupError, sqlite3.Error) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    if not folders:
        print("O usuário não tem projetos.")
    for folder in folders:
        print(f"Relatório gerado em {folder}")
    if args.com_conteudo:
        print("Atenção: os arquivos incluem conteúdo dos projetos. Trate-os como confidenciais.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
