"""Prévia durante a geração de HU e a análise das fontes: leitura incremental, streaming e progresso do job."""

import json

import pytest
import requests

from app.core.errors import ExternalServiceError
from app.integrations.ollama import OllamaClient
from app.integrations.openai_compatible import OpenAICompatibleClient
from app.llm.partial import PartialListReader
from app.services import preview
from app.services.generation import run_generation, start_generation
from app.services.source_analysis import run_source_analysis, start_source_analysis
from tests.conftest import ensure_approved_analysis

ANSWER = {
    "historias": [
        {"id": "H1", "titulo": "Emitir boletim", "perfil": "coordenador", "funcionalidade": "emitir o boletim",
         "beneficio": "acompanhar a turma", "fontes": [{"trecho_id": "F1", "citacao": 'texto com { e " e \\ e ]'}]},
        {"id": "H2", "titulo": "Lançar nota", "perfil": "professor", "funcionalidade": "lançar a nota",
         "beneficio": None, "fontes": []},
    ],
    "lacunas_conjunto": [{"tipo": "fluxo_incompleto", "historias": ["H1"], "descricao": "x"}],
}


def feed_in_pieces(reader, text, size):
    found = []
    for start in range(0, len(text), size):
        found += [item for _, item in reader.feed(text[start:start + size])]
    return found


# ---------- leitura incremental ----------

@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize("size", [1, 3, 64])
def test_reader_returns_each_story_once_compact_or_indented(indent, size):
    text = json.dumps(ANSWER, ensure_ascii=False, indent=indent)
    assert feed_in_pieces(PartialListReader(["historias"]), text, size) == ANSWER["historias"]


def test_reader_returns_story_as_soon_as_it_closes():
    text = json.dumps(ANSWER, ensure_ascii=False)
    end_first = text.index('"id": "H2"')
    reader = PartialListReader(["historias"])
    assert reader.feed(text[:end_first]) == [("historias", ANSWER["historias"][0])]  # H1 antes do fim da resposta
    assert reader.feed(text[end_first:]) == [("historias", ANSWER["historias"][1])]


def test_reader_ignores_other_lists_text_before_json_and_reset_restarts():
    text = "```json\n" + json.dumps({"outros": [{"a": 1}], "historias": [{"b": 2}], "fim": [{"c": 3}]})
    reader = PartialListReader(["historias"])
    assert reader.feed(text) == [("historias", {"b": 2})]
    reader.reset()
    assert reader.feed('{"historias": [{"d": 4}]}') == [("historias", {"d": 4})]


@pytest.mark.parametrize("indent", [None, 2])
def test_reader_finds_lists_inside_parent_object_only(indent):
    data = {"usuarios": [{"fora": 1}],
            "analise": {"sistema": "x", "usuarios": [{"papel": "a", "fontes": ["F1"]}], "outros": [{"n": 1}],
                        "funcionalidades": [{"descricao": "b", "extra": {"usuarios": [{"z": 1}]}}, {"descricao": "c"}]}}
    reader = PartialListReader(["usuarios", "funcionalidades"], parent=("analise",))
    found = []
    text = json.dumps(data, indent=indent)
    for start in range(0, len(text), 2):
        found += reader.feed(text[start:start + 2])
    assert found == [("usuarios", data["analise"]["usuarios"][0]),
                     ("funcionalidades", data["analise"]["funcionalidades"][0]),
                     ("funcionalidades", data["analise"]["funcionalidades"][1])]


# ---------- streaming nos adaptadores ----------

class StreamResponse:
    def __init__(self, lines, status=200, error=None):
        self.lines, self.status_code, self.text, self.error = lines, status, "erro", error

    def iter_lines(self):
        for line in self.lines:
            yield line.encode("utf-8")
        if self.error:
            raise self.error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class StreamSession:
    def __init__(self, responses):
        self.responses, self.posts, self.headers = list(responses), [], {}

    def post(self, url, timeout, json=None, stream=False, **kwargs):
        self.posts.append((url, json, stream))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class Recorder:
    def __init__(self):
        self.chunks, self.resets = [], 0

    def reset(self):
        self.resets += 1

    def feed(self, chunk):
        self.chunks.append(chunk)


def ollama_lines(text, size=4, **final):
    lines = [json.dumps({"message": {"content": text[i:i + size]}, "done": False}) for i in range(0, len(text), size)]
    return lines + [json.dumps({"message": {"content": ""}, "done": True, **final})]


def ollama(responses):
    return OllamaClient("http://ollama:11434", "qwen", "bge-m3", session=StreamSession(responses))


def test_ollama_streams_only_with_listener_and_returns_same_json(caplog):
    text = '{"historias": [{"funcionalidade": "emitir"}]}'
    client, recorder = ollama([StreamResponse(ollama_lines(text, eval_count=12, eval_duration=1_000_000_000))]), Recorder()
    with caplog.at_level("INFO", logger="app.integrations.ollama"):
        assert client.generate_json("sys", "p", listener=recorder) == json.loads(text)
    url, payload, stream = client.session.posts[0]
    assert payload["stream"] is True and stream is True
    assert "".join(recorder.chunks) == text and recorder.resets == 1
    assert "saída 12 tokens" in caplog.text  # métricas da última linha


def test_ollama_retry_resets_listener_and_error_line_fails():
    retry = ollama([StreamResponse(ollama_lines("não é json")), StreamResponse(ollama_lines('{"ok": 1}'))])
    recorder = Recorder()
    assert retry.generate_json("sys", "p", listener=recorder) == {"ok": 1}
    assert recorder.resets == 2
    failing = ollama([StreamResponse([json.dumps({"error": "sem memória"})])])
    with pytest.raises(ExternalServiceError, match="sem memória"):
        failing.generate_json("sys", "p", listener=Recorder())


def test_stream_errors_become_external_errors():
    with pytest.raises(ExternalServiceError, match="HTTP 500"):
        ollama([StreamResponse([], status=500)]).generate_json("s", "p", listener=Recorder())
    with pytest.raises(ExternalServiceError, match="Tempo esgotado ao receber"):
        ollama([StreamResponse(ollama_lines('{"a"')[:1], error=requests.ReadTimeout())]).generate_json(
            "s", "p", listener=Recorder())
    with pytest.raises(ExternalServiceError, match="Não foi possível conectar"):
        ollama([requests.ConnectionError()]).generate_json("s", "p", listener=Recorder())


def test_openai_compatible_streams_server_sent_events():
    text = '{"historias": []}'
    events = [": keep-alive"] + [
        "data: " + json.dumps({"choices": [{"delta": {"content": text[i:i + 5]}}]}) for i in range(0, len(text), 5)
    ] + ["data: " + json.dumps({"choices": [], "usage": {}}), "data: [DONE]"]
    session = StreamSession([StreamResponse(events)])
    client = OpenAICompatibleClient("http://llm/v1", "m", "e", api_key="k", session=session)
    recorder = Recorder()
    assert client.generate_json("sys", "p", listener=recorder) == {"historias": []}
    assert session.posts[0][1]["stream"] is True and "".join(recorder.chunks) == text


# ---------- prévia no job de geração ----------

def test_generation_writes_preview_while_running_and_drops_it_at_the_end(container, project_id, audio_id, monkeypatch):
    snapshots = []
    original = preview.JobProgress._write

    def spy(self):
        snapshots.append([dict(item) for item in self.preview])
        original(self)

    monkeypatch.setattr(preview.JobProgress, "_write", spy)
    ensure_approved_analysis(container, project_id)
    with container.uow() as uow:
        job = start_generation(uow, project_id, [audio_id], [], "ana")
    run_generation(container, job["id"])
    with container.uow() as uow:
        result = uow.jobs.get(job["id"])["resultado"]
    previews = [s for s in snapshots if s]
    assert previews, "a prévia não foi gravada durante o job"
    lengths = [len(s) for s in previews]
    assert lengths[0] == 1 and lengths == sorted(lengths)  # cresce história a história; as etapas seguintes a mantêm
    final_preview = previews[-1]
    assert {item["lote"] for item in final_preview} == {1}
    assert all(item["titulo"] and item["historia"].startswith("Como ") for item in final_preview)
    assert len(final_preview) == len(result["historias_criadas"])
    assert "previa" not in result  # ao concluir, as histórias gravadas substituem a prévia
    assert container.llm.streamed == ["GERACAO_US_QUS"]  # só a geração de HU usa streaming


def test_source_analysis_writes_items_preview_without_codes(container, project_id, audio_id, monkeypatch):
    snapshots = []
    original = preview.JobProgress._write

    def spy(self):
        snapshots.append((self.preview_key, [dict(item) for item in self.preview]))
        original(self)

    monkeypatch.setattr(preview.JobProgress, "_write", spy)
    with container.uow() as uow:
        job = start_source_analysis(uow, project_id, [audio_id], [], "ana")
    run_source_analysis(container, job["id"])
    with container.uow() as uow:
        finished = uow.jobs.get(job["id"])
    key, items = snapshots[-1]
    assert key == "itens" and [i["tipo"] for i in items] == ["usuario", "requisito_negocio", "funcionalidade"]
    assert items[2] == {"lote": 1, "tipo": "funcionalidade", "texto": "emitir o boletim da turma",
                        "complemento": "coordenador pedagógico"}
    assert all("codigo" not in i for i in items)  # o código pode mudar na mescla com a análise anterior
    assert finished["status"] == "concluido" and "previa" not in finished["resultado"]
    assert container.llm.streamed == ["ANALISE_FONTES"]


def test_preview_item_matches_saved_story_text_and_skips_stories_without_functionality():
    assert preview.preview_item({"titulo": "x"}, 1) is None
    assert preview.preview_item({"funcionalidade": None, "perfil": "ana"}, 1) is None
    item = preview.preview_item({"titulo": "Emitir boletim", "perfil": "coordenador", "funcionalidade": "Emitir o boletim",
                                 "beneficio": None}, 2)
    assert item == {"lote": 2, "titulo": "Emitir boletim",
                    "historia": "Como coordenador, quero emitir o boletim, para [A DEFINIR: benefício]."}
