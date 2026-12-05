# Segurança — ReqScriba Backend v1

O ReqScriba roda localmente e processa material potencialmente confidencial (reuniões e documentos
de clientes). As práticas abaixo são obrigatórias.

## 1. Sanitização e validação de entradas

- Todo corpo JSON é validado por Pydantic com `extra="forbid"`, tipos estritos, limites de tamanho
  (ex.: título ≤ 200, textos de HU ≤ 2000, pergunta ≤ 1000) e enums para status.
- Strings são aparadas; strings compostas só de espaços são rejeitadas.
- Parâmetros de busca têm tamanho mínimo/máximo; a busca textual é feita em Python sobre texto
  normalizado (sem acentos, sem diferenciar maiúsculas), sem interpolar o termo em SQL.
- **SQL injection:** 100% das consultas usam parâmetros (`?`); nenhuma concatenação de valores do usuário.

## 2. Uploads

- Lista branca de extensões; verificação de assinatura binária (magic bytes); limite de tamanho
  aplicado durante a escrita em streaming (o arquivo nunca é lido inteiro na memória).
- Nome do arquivo saneado (`[A-Za-z0-9._-]`, sem `..`, sem caminhos) e prefixado por UUID;
  o nome original só é guardado como metadado.
- Arquivos ficam fora de qualquer diretório servido estaticamente; o download passa pela API,
  que resolve o caminho a partir do banco e confere que está dentro de `data/uploads/`.

## 3. Evitar XSS

- A API só responde `application/json` (exceto o download do áudio, com `content-type` de áudio e
  `Content-Disposition: inline` com nome saneado).
- Conteúdo vindo do LLM, de transcrições e de documentos é tratado como **texto não confiável**:
  é armazenado como está e o frontend deve renderizá-lo escapado (nunca como HTML).
- Cabeçalhos de segurança: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`.

## 4. Injeção de prompt

- Fontes são delimitadas e rotuladas; o prompt instrui o modelo a tratá-las como dados.
- A saída do LLM nunca executa ações: é validada, normalizada e vira sugestão sujeita a aprovação.
- Evidências são copiadas do banco, não do texto gerado.

## 5. Dados sensíveis

- Nenhum segredo no código; configuração via ambiente/`.env` (`.env` no `.gitignore`).
- Logs não contêm conteúdo de transcrições, documentos ou HU — apenas ids, tamanhos e durações.
- Mensagens de erro 500 são genéricas; o detalhe técnico fica só no log.
- **Por padrão, todo processamento é local** (Ollama, Whisper, SQLite, Chroma) e nenhum dado sai da máquina.
  Com um provedor de LLM ou embeddings fora dela, trechos de transcrições e documentos **são enviados a esse
  servidor**: confirme se o material pode ser compartilhado e quais são os termos do provedor. A API
  registra um aviso no log ao iniciar nessa configuração.
- O aviso não bloqueia o envio: a decisão de usar um provedor externo é de quem configura.
- Chaves de API ficam só no ambiente/`.env`; não aparecem no `repr` de `Settings`, em logs nem em erros.
- Excluir um projeto remove banco, vetores e arquivos associados. Ficam só os eventos do registro de uso
  (`eventos_uso`), que não têm conteúdo: ids, tipos, rotas, status, durações, contagens e versões.
- O registro de uso nunca grava conteúdo (texto de HU, critério, trecho, transcrição, nome de arquivo ou motivo);
  um teste procura um marcador do conteúdo dentro de `eventos_uso`. O relatório (`make relatorio`) anonimiza os
  nomes e só inclui conteúdo com `--com-conteudo`.

## 6. Validação no cliente

O frontend (projeto separado) deve repetir validações básicas (extensão, tamanho, campos obrigatórios) para
feedback imediato — **mas a validação do servidor é a única confiável** e nunca deve ser relaxada.

## 7. Autenticação e controle de acesso

- Login por e-mail e senha (`/auth/login`); cadastro aberto (`/auth/cadastro`). Senhas só como hash scrypt com
  salt; a resposta de credenciais inválidas é a mesma para e-mail inexistente, senha errada e conta inativa.
- Sessão por token aleatório enviado em `Authorization: Bearer`; o banco guarda só o SHA-256 dele, com expiração
  (`REQSCRIBA_SESSION_HOURS`) e revogação no logout. Toda rota exige sessão, exceto `/health`, cadastro e login.
- `?token=` só é aceito em `GET /audios/{id}/arquivo` (o `<audio src>` não envia cabeçalhos).
- Cada projeto tem dono (`usuario_id`); recurso de projeto de outro usuário responde `404`
  (`require_project_access` em `api/deps.py`).
- O responsável registrado em versões, decisões e respostas é o nome do usuário logado; `X-Usuario` é ignorado.
- Preparado para recuperação de senha e código por e-mail (tabela `codigos_verificacao`, ver D50 em
  `architecture.md`). **Fora do escopo atual:** limite de tentativas de login (use o proxy reverso, §9).

## 8. Separação clara de dados

- Cada recurso é acessado por id e validado contra seu projeto (fontes de outro projeto são rejeitadas
  na geração/análise).
- Vetores no Chroma carregam `projeto_id` e toda consulta filtra por ele.
- Uploads separados por pasta `projeto_<id>`.

## 9. Disponibilidade e abuso

- Limites de tamanho de upload e de lote do LLM evitam exaustão de memória.
- CORS restrito às origens configuradas em `REQSCRIBA_CORS_ORIGINS`: liste as origens exatas do frontend,
  sem curinga. CORS só limita navegadores; `make run` escuta em `0.0.0.0`,
  então a API fica acessível a outras máquinas da rede, sem controle de acesso.
- Recomendado para uso em rede: proxy reverso com TLS e rate limiting (fora do escopo da v1).

## 10. Dependências

- Versões mínimas fixadas em `requirements*.txt`; revisar com `pip-audit` periodicamente.
