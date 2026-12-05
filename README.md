# ReqScriba

Gerador e analisador de **Histórias de Usuário** apoiado por LLM, com arquitetura
**Human-in-the-Loop**. Transforma gravações de reuniões de elicitação e documentos do cliente em um
backlog rastreável, avaliado pelo framework **Quality User Story (QUS)**, e conduz rodadas
iterativas de esclarecimento com os stakeholders. Por padrão, tudo roda localmente.

Este repositório contém o **backend e a API REST**. O frontend é um projeto separado, que se conecta
por HTTP: veja o [guia de integração](docs/ux-guidelines.md#8-integração-do-frontend).

## Stack

| Camada | Tecnologia |
|---|---|
| API | Python 3.11+ · FastAPI (JSON) |
| Persistência | SQLite (`sqlite3` da stdlib) |
| Banco vetorial | ChromaDB (persistente, cosseno) |
| LLM | Configurável (Ollama ou API compatível com OpenAI). Padrão: Qwen 3.8 27B no Ollama |
| Embeddings | Configurável. Padrão: `bge-m3` no Ollama |
| Chunking | Divisão recursiva por fronteiras estruturais (docs) · janelas de segmentos (transcrições) |
| Transcrição | faster-whisper (opcional): local ou em servidor remoto com GPU |
| Documentos | pypdf · python-docx · TXT/MD |

## Funcionalidades

- **Fontes:** upload de áudio (mp3, wav, m4a, ogg, flac, webm, mp4) e documentos (pdf, docx, txt, md),
  com validação, estados (`pendente → processando → concluido | erro`) e reprocessamento.
- **Transcrição:** segmentos com tempos, busca sem acento/maiúsculas, correção que alimenta as
  próximas extrações e link para o momento exato do áudio.
- **Geração de HU:** "Como [perfil], quero [funcionalidade], para [benefício]", com
  `[A DEFINIR: …]` quando falta informação, critérios de aceitação e evidências (trecho + tempo/página).
- **Revisão humana:** editar, aprovar, desaprovar; backlog aprovado separado.
- **Qualidade QUS:** 13 critérios (8 individuais + 5 de conjunto), porcentagem e faixa, histórico,
  comparação entre avaliações, defeitos e lacunas, visão geral do projeto.
- **Follow-up:** perguntas por defeito com justificativa, limitações explícitas, revisão,
  agrupamento por história ou tipo de defeito e registro de respostas.
- **Evolução iterativa:** novas fontes analisadas via RAG → sugestões (complementa, contradiz,
  novo requisito) com comparação atual × proposto; nada muda sem aprovação.
- **Rastreabilidade e versões:** evidências por versão, origem manual/IA, responsável e data.

## Como instalar

Pré-requisitos: Python 3.11+ e [Ollama](https://ollama.com). Para transcrever, instale o
faster-whisper (`make install-asr`), que decodifica o áudio via PyAV sem exigir `ffmpeg` instalado.

```bash
git clone <repo> reqscriba && cd reqscriba
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
make install          # ou: pip install -r requirements-dev.txt
make install-asr      # opcional: transcrição local (faster-whisper)
cp .env.example .env  # ajuste se necessário

ollama pull qwen3.8:27b    # modelo grande (precisa de GPU); em máquina modesta, use qwen3.5:4b e NUM_CTX 8192
ollama pull bge-m3
```

## Como rodar

```bash
ollama serve          # se ainda não estiver rodando
make run              # http://localhost:8000
```

No Windows sem `make`:

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Documentação interativa: <http://localhost:8000/docs> (Swagger) e `/redoc`
- Saúde: `GET http://localhost:8000/api/v1/health`
- Contas: cadastro em `POST /api/v1/auth/cadastro` ou pelo terminal com
  `python -m app.workers.users --nome "Ana" --email ana@exemplo.com` (senha pedida sem eco; `make user`).
  Toda rota, exceto saúde, cadastro e login, exige `Authorization: Bearer <token>`; cada usuário só vê os
  próprios projetos. Projetos criados antes do login ficam sem dono até o comando rodar com
  `--atribuir-projetos-sem-dono`.

Exemplo rápido com `curl`:

```bash
API=http://localhost:8000/api/v1
# entre (ou crie a conta em /auth/cadastro com nome, email e senha) e guarde o token
TOKEN=$(curl -s -X POST $API/auth/login -H 'Content-Type: application/json' \
     -d '{"email":"ana@exemplo.com","senha":"..."}' | python -c 'import sys,json;print(json.load(sys.stdin)["token"])')
AUTH="Authorization: Bearer $TOKEN"
curl -s -X POST $API/projetos -H "$AUTH" -H 'Content-Type: application/json' -d '{"titulo":"Sistema Escolar"}'
curl -s -X POST $API/projetos/1/audios -H "$AUTH" -F arquivo=@reuniao1.mp3
curl -s -H "$AUTH" $API/audios/1                                   # acompanhe o status
curl -s -X POST $API/projetos/1/documentos -H "$AUTH" -F arquivo=@escopo.pdf
curl -s -X POST $API/projetos/1/analises/gerar -H 'Content-Type: application/json' \
     -H "$AUTH" -d '{"audio_ids":[1],"documento_ids":[1]}'
curl -s -H "$AUTH" $API/jobs/<job_id>                              # analise_id
curl -s -X PATCH $API/analises/<analise_id> -H 'Content-Type: application/json' \
     -H "$AUTH" -d '{"revisada":true}'          # revisar os itens e aprovar
curl -s -X POST $API/projetos/1/historias/gerar -H 'Content-Type: application/json' \
     -H "$AUTH" -d '{"audio_ids":[1],"documento_ids":[1]}'
curl -s -H "$AUTH" $API/jobs/<job_id>                              # historias_criadas
curl -s -X POST -H "$AUTH" $API/historias/1/avaliar                # QUS
curl -s -X POST -H "$AUTH" $API/historias/1/perguntas/gerar
```

Sem modelo de embeddings? Use `REQSCRIBA_EMBEDDINGS_PROVIDER=hash` (busca semântica de menor qualidade).

## Como trocar o provedor de LLM

O Ollama é o padrão. Para usar qualquer servidor com API compatível com a da OpenAI, local ou em nuvem,
configure o `.env`:

```bash
REQSCRIBA_LLM_PROVIDER=openai_compatible
REQSCRIBA_LLM_BASE_URL=http://localhost:1234/v1
REQSCRIBA_LLM_API_KEY=                # se o servidor exigir
REQSCRIBA_LLM_MODEL=nome-do-modelo
```

LLM e embeddings são independentes, e os nomes dos modelos devem ser exatamente os listados pelo servidor
em `GET {base}/models`. Confira o resultado em `GET /api/v1/health`.

- **Privacidade:** com um servidor fora da sua máquina, trechos de reuniões e documentos são enviados a ele.
- **Trocar o modelo de embeddings:** pare a API e rode `make reindex` (no Windows sem `make`:
  `.venv\Scripts\python.exe -m app.workers.reindex`). Até lá, `/health` indica
  `reindexacao_pendente` e a busca não encontra os trechos já existentes.
- **Atualizando uma instalação anterior:** rode `make reindex` uma vez, pois o índice agora é separado por modelo.
- **Qualidade:** varia por modelo. Se a capacidade for diferente, ajuste `REQSCRIBA_GENERATION_BATCH_CHARS`.
- **Tempo de geração:** com fontes grandes (modo lotes), a consolidação final melhora as HU, mas acrescenta
  uma chamada ao LLM; desligue-a com `REQSCRIBA_GENERATION_CONSOLIDATION=false`. A passada de contexto prévia
  (`REQSCRIBA_GENERATION_CONTEXT_PASS`) só roda na análise das fontes e na análise de novas fontes sem análise
  aprovada; a geração de HU usa a análise aprovada no lugar dela.
- **Histórias e critérios em etapas separadas:** o job de geração escreve as HU (`GERACAO_US_QUS`) e depois os
  critérios de aceitação (`GERACAO_CRITERIOS_ACEITACAO`), com as etapas e durações em `resultado.etapas`. Para
  gerar critérios depois, use `POST /api/v1/historias/{id}/criterios/gerar` ou
  `POST /api/v1/projetos/{id}/criterios/gerar`. Os prompts ficam em `app/llm/templates/` e os schemas em
  `app/llm/schemas/`.
- **Modelos com *thinking*:** prefira o provedor `ollama` para modelos do Ollama. Só ele envia `think: false`,
  e o `qwen3.5:4b` não respondeu em 240 s pela API `/v1`, contra 36 s pela API nativa.

## Transcrição em servidor remoto (GPU)

Por padrão, o `faster-whisper` roda dentro da API, na sua máquina. Para usar um modelo maior (ex.: `large-v3`)
numa máquina com GPU, acessada por túnel SSH como o Ollama, suba lá o servidor mínimo de
[`req-scriba-asr`](../req-scriba-asr/README.md) (repositório separado, instalação sem root) e configure:

```bash
REQSCRIBA_TRANSCRIPTION_PROVIDER=openai_compatible
REQSCRIBA_TRANSCRIPTION_BASE_URL=http://localhost:9001/v1   # porta local do túnel
REQSCRIBA_WHISPER_MODEL=large-v3
```

O backend continua local; o servidor só recebe o áudio, devolve os segmentos e não guarda nada. Qualquer
serviço com a rota `/v1/audio/transcriptions` da OpenAI (formato `verbose_json`) também funciona
(`REQSCRIBA_TRANSCRIPTION_API_KEY` se exigir chave). Confira em `GET /api/v1/health`
(`componentes.transcricao`). Excluir um áudio durante a transcrição remota descarta o resultado quando a
resposta chega (não interrompe o servidor).

## Como testar

```bash
make test             # pytest -q
```

No Windows sem `make`:

```powershell
.venv\Scripts\python.exe -m pytest -q
```

A suíte usa fakes para LLM, ASR, embeddings e banco vetorial — não precisa de Ollama nem Whisper.
Os testes de API (`tests/test_api.py`) e do ChromaDB real são ignorados automaticamente se
`fastapi`/`httpx`/`chromadb` não estiverem instalados.

## Relatório de uso (estudo de caso)

A API registra, sem nenhum conteúdo, o tempo e o status de cada operação de escrita (`POST`, `PATCH`, `DELETE`,
exceto login e cadastro), as aprovações e desaprovações de HU, as exclusões e o modelo e as versões de prompt usados
(tabela `eventos_uso`; ver D54–D59 em `docs/architecture.md`). O relatório junta esse registro com o resto do banco,
por projeto de um participante:

```bash
make relatorio EMAIL=ana@exemplo.com CODIGO=P1            # todos os projetos da conta
make relatorio EMAIL=ana@exemplo.com CODIGO=P1 PROJETO=3  # só um projeto
```

No Windows sem `make`:

```powershell
.venv\Scripts\python.exe -m app.workers.relatorio_uso --email ana@exemplo.com --codigo P1 [--projeto 3]
```

Opções: `--saida` (pasta, padrão `relatorios/`), `--db` (padrão: o banco do `.env`) e `--com-conteudo`. O script lê
uma cópia consistente do SQLite, então pode rodar com a API no ar. Cada projeto vira uma pasta
`<código>_projeto<n>_<data-hora>` com:

| Arquivo | Conteúdo |
|---|---|
| `eventos.csv` | Linha do tempo única: fontes, jobs, versões, critérios, propostas, auditorias, avaliações, aprovações/desaprovações, exclusões e as requisições que não aparecem em outra tabela (falhas e operações síncronas com LLM) |
| `resumo_por_dia.csv` | Eventos por dia (horário de Brasília) e tipo |
| `resumo.csv` | Indicadores do projeto: totais, tempos dos jobs e de cada operação (n, média, mediana, mín, máx), falhas por operação, aprovações, exclusões por entidade, intervenções, modelos e versões de prompt |
| `operacoes.csv` | Cada requisição de escrita: operação ("Gerar critérios (uma HU)", "Aprovar HU"…), rota, status, sucesso, duração, modelo, versões de prompt, job e código de erro |
| `intervencoes.csv` | Uma linha por mudança do participante: edições manuais (contra a versão anterior) e propostas da IA ajustadas antes de aprovar (contra o que a IA propôs). Colunas `categoria` e `nota_pesquisador` vazias, para o pesquisador preencher |
| `exclusoes.csv` | O que foi excluído, com dados que não são conteúdo (status, tamanho, quantas HUs usavam a fonte) |
| `jobs.csv`, `fontes.csv`, `historias.csv`, `versoes.csv`, `criterios.csv`, `sugestoes.csv`, `auditorias.csv`, `revisoes_auditoria.csv`, `avaliacoes.csv`, `analises.csv`, `perguntas.csv` | Uma tabela por entidade |
| `metadados.json` | Quando e como foi gerado, modelos, versões de prompt, commit do backend e os limites do registro |

**Anonimização:** o nome do participante vira o código (`P1`), "sistema" fica igual e qualquer outro nome vira
"outro"; os projetos viram `projeto1`, `projeto2`… pela ordem de criação. Por padrão nenhum conteúdo sai (títulos,
textos, critérios, nomes de arquivo, motivos e observações). `--com-conteudo` inclui esses campos (em
`intervencoes.csv`, as colunas `antes`, `depois` e `observacao_versao`), para escolher exemplos: trate esses
arquivos como confidenciais.

**Recomendação para o estudo:** gere o relatório ao fim de cada dia e copie a pasta para fora da máquina (o banco
pode ser perdido, e um projeto excluído não gera mais relatório, embora o registro da exclusão fique).

## Estrutura de pastas

```
app/
├── main.py              # create_app(): FastAPI, CORS, cabeçalhos de segurança, erros JSON
├── core/                # config, erros, container de dependências, tempo
├── db/                  # schema.sql, conexão SQLite, UnitOfWork
├── repositories/        # SQL por agregado
├── domain/              # regras puras: QUS, formato de HU, similaridade, chunking, enums
├── integrations/        # Provedores de LLM, embeddings, ChromaDB, Whisper, extratores, armazenamento
├── llm/                 # prompts e normalização de respostas
├── services/            # casos de uso + presenters (JSON)
├── workers/             # tarefas de background e comandos (usuários, reindexação, relatório de uso)
├── schemas/             # modelos Pydantic (OpenAPI)
└── api/                 # dependências, routers e registro de uso das requisições
docs/                    # PRD, specs, regras, arquitetura, tarefas, testes, UX, segurança
tests/                   # pytest + fakes
```

Detalhes em [`docs/architecture.md`](docs/architecture.md) e [`docs/specs.md`](docs/specs.md).

## Roadmap

- [x] v1 backend: US-01 a US-20, API documentada, testes
- [ ] Autenticação (JWT) e papéis por projeto
- [ ] Fila dedicada para jobs e retomada após reinício
- [ ] Diarização de falantes e OCR de PDFs digitalizados
- [ ] Exportação (CSV, Jira) e painel de métricas da pesquisa

## Licença

MIT — veja o arquivo [`LICENSE`](LICENSE).
