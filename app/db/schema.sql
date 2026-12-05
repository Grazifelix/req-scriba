-- Schema do ReqScriba (SQLite). Idempotente: aplicado a cada inicialização.

-- Contas de acesso. O e-mail é gravado em minúsculas; a senha só como hash scrypt (app/core/security.py).
-- email_verificado_em e dois_fatores_ativo preparam a verificação de e-mail e o código de autenticação por e-mail.
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 1,
    email_verificado_em TEXT,
    dois_fatores_ativo INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

-- Sessões de login: só o SHA-256 do token é gravado.
CREATE TABLE IF NOT EXISTS sessoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    criado_em TEXT NOT NULL,
    expira_em TEXT NOT NULL,
    revogada_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_sessoes_usuario ON sessoes(usuario_id);

-- Códigos de uso único enviados por e-mail (recuperação de senha e autenticação por código). Só o hash é gravado.
CREATE TABLE IF NOT EXISTS codigos_verificacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    finalidade TEXT NOT NULL CHECK (finalidade IN ('recuperacao_senha', 'autenticacao_email')),
    codigo_hash TEXT NOT NULL,
    tentativas INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    expira_em TEXT NOT NULL,
    usado_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_codigos_usuario ON codigos_verificacao(usuario_id, finalidade);

CREATE TABLE IF NOT EXISTS projetos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER REFERENCES usuarios(id) ON DELETE CASCADE,
    titulo TEXT NOT NULL,
    descricao TEXT,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    nome_arquivo TEXT NOT NULL,
    caminho_arquivo TEXT NOT NULL,
    tipo_conteudo TEXT,
    tamanho_bytes INTEGER NOT NULL,
    duracao_segundos REAL,
    status TEXT NOT NULL,
    mensagem_erro TEXT,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    processado_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_audios_projeto ON audios(projeto_id);

CREATE TABLE IF NOT EXISTS segmentos_transcricao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audio_id INTEGER NOT NULL REFERENCES audios(id) ON DELETE CASCADE,
    posicao INTEGER NOT NULL,
    inicio_segundos REAL NOT NULL,
    fim_segundos REAL NOT NULL,
    texto TEXT NOT NULL,
    texto_original TEXT NOT NULL,
    editado INTEGER NOT NULL DEFAULT 0,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_segmentos_audio ON segmentos_transcricao(audio_id, posicao);

CREATE TABLE IF NOT EXISTS documentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    nome_arquivo TEXT NOT NULL,
    caminho_arquivo TEXT NOT NULL,
    tipo_conteudo TEXT,
    tamanho_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    mensagem_erro TEXT,
    texto_extraido TEXT,
    total_paginas INTEGER,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    processado_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_documentos_projeto ON documentos(projeto_id);

CREATE TABLE IF NOT EXISTS trechos_fonte (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    tipo_fonte TEXT NOT NULL CHECK (tipo_fonte IN ('audio', 'documento')),
    fonte_id INTEGER NOT NULL,
    nome_arquivo TEXT NOT NULL,
    posicao INTEGER NOT NULL,
    texto TEXT NOT NULL,
    localizacao TEXT NOT NULL,
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_trechos_fonte ON trechos_fonte(tipo_fonte, fonte_id, posicao);

CREATE TABLE IF NOT EXISTS historias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    codigo TEXT NOT NULL,
    titulo TEXT NOT NULL,
    perfil TEXT,
    funcionalidade TEXT,
    beneficio TEXT,
    historia TEXT NOT NULL,
    criterios_aceitacao TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    informacoes_ausentes TEXT NOT NULL DEFAULT '[]',
    afirmacoes_sem_evidencia TEXT NOT NULL DEFAULT '[]',
    sugestao_scriba TEXT,
    origem TEXT NOT NULL,
    versao_atual INTEGER NOT NULL DEFAULT 1,
    qualidade_porcentagem REAL,
    qualidade_status TEXT,
    qualidade_avaliacao_id INTEGER,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    UNIQUE (projeto_id, codigo)
);
CREATE INDEX IF NOT EXISTS ix_historias_projeto ON historias(projeto_id, status);

CREATE TABLE IF NOT EXISTS versoes_historia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    historia_id INTEGER NOT NULL REFERENCES historias(id) ON DELETE CASCADE,
    numero INTEGER NOT NULL,
    tipo_alteracao TEXT NOT NULL CHECK (tipo_alteracao IN ('manual', 'automatica')),
    origem_alteracao TEXT NOT NULL,
    conteudo TEXT NOT NULL,
    evidencia_ids TEXT NOT NULL DEFAULT '[]',
    criterio_ids TEXT NOT NULL DEFAULT '[]',
    fontes TEXT NOT NULL DEFAULT '[]',
    status_historia TEXT,
    responsavel TEXT NOT NULL,
    sugestao_atualizacao_id INTEGER,
    observacao TEXT,
    criado_em TEXT NOT NULL,
    UNIQUE (historia_id, numero)
);

CREATE TABLE IF NOT EXISTS evidencias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    historia_id INTEGER NOT NULL REFERENCES historias(id) ON DELETE CASCADE,
    tipo_fonte TEXT NOT NULL,
    fonte_id INTEGER NOT NULL,
    nome_arquivo TEXT NOT NULL,
    trecho_id INTEGER,
    trecho TEXT NOT NULL,
    localizacao TEXT NOT NULL,
    afirmacao TEXT,
    afirmacoes_sustentadas TEXT NOT NULL DEFAULT '[]',
    origem TEXT NOT NULL CHECK (origem IN ('extracao', 'atualizacao')),
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_evidencias_historia ON evidencias(historia_id);

-- Critérios de aceitação: id permanente; versao_historia = versão da HU em que o critério entrou.
-- Um critério substituído (edição ou nova geração) não é apagado: fica com status 'substituido'.
-- (historias.criterios_aceitacao é a coluna antiga, mantida só para rollback; não é mais gravada.)
CREATE TABLE IF NOT EXISTS criterios_aceitacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    historia_id INTEGER NOT NULL REFERENCES historias(id) ON DELETE CASCADE,
    codigo TEXT NOT NULL,
    posicao INTEGER NOT NULL,
    titulo TEXT NOT NULL,
    criterio TEXT NOT NULL,
    dado TEXT,
    quando TEXT,
    entao TEXT,
    fontes TEXT NOT NULL DEFAULT '[]',
    informacoes_ausentes TEXT NOT NULL DEFAULT '[]',
    afirmacoes_sem_evidencia TEXT NOT NULL DEFAULT '[]',
    origem TEXT NOT NULL CHECK (origem IN ('ia', 'manual', 'legado')),
    versao_historia INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('vigente', 'substituido')),
    substituido_na_versao INTEGER,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    -- Validade em relação à HU (Milestone 5): 'valido' ou 'desatualizado' (a HU mudou depois do critério).
    situacao TEXT NOT NULL DEFAULT 'valido',
    validado_na_versao INTEGER,
    desatualizado_na_versao INTEGER,
    motivo_situacao TEXT
);
CREATE INDEX IF NOT EXISTS ix_criterios_historia ON criterios_aceitacao(historia_id, status, posicao);

-- Auditoria semântica das evidências (prompt VALIDACAO_EVIDENCIAS). Nunca altera a HU nem os critérios.
CREATE TABLE IF NOT EXISTS auditorias_evidencia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    historia_id INTEGER NOT NULL REFERENCES historias(id) ON DELETE CASCADE,
    versao_historia INTEGER NOT NULL,
    origem TEXT NOT NULL CHECK (origem IN ('geracao', 'sob_demanda', 'lote')),
    job_id TEXT,
    componentes TEXT NOT NULL DEFAULT '[]',
    criterios TEXT NOT NULL DEFAULT '[]',
    problemas_conjunto TEXT NOT NULL DEFAULT '[]',
    resumo TEXT NOT NULL DEFAULT '{}',
    revisoes TEXT NOT NULL DEFAULT '[]',
    modelo TEXT,
    versao_prompt TEXT,
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_auditorias_historia ON auditorias_evidencia(historia_id, id);

-- Migrações de dados já aplicadas (cada uma roda uma única vez).
CREATE TABLE IF NOT EXISTS migracoes (
    nome TEXT PRIMARY KEY,
    aplicada_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS avaliacoes_qualidade (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    historia_id INTEGER NOT NULL REFERENCES historias(id) ON DELETE CASCADE,
    versao_historia INTEGER NOT NULL,
    porcentagem REAL NOT NULL,
    status TEXT NOT NULL,
    criterios_atendidos INTEGER NOT NULL,
    avaliacao_criterios TEXT NOT NULL,
    analise_transversal_conjunto TEXT NOT NULL,
    lacunas TEXT NOT NULL DEFAULT '[]',
    reescrita_sugerida TEXT,
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_avaliacoes_historia ON avaliacoes_qualidade(historia_id, id);

CREATE TABLE IF NOT EXISTS perguntas_followup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    historia_id INTEGER NOT NULL REFERENCES historias(id) ON DELETE CASCADE,
    avaliacao_id INTEGER,
    defeito_chave TEXT NOT NULL,
    tipo_defeito TEXT NOT NULL,
    descricao_defeito TEXT NOT NULL,
    pergunta TEXT NOT NULL,
    justificativa TEXT NOT NULL,
    status TEXT NOT NULL,
    resposta TEXT,
    resposta_tipo_fonte TEXT,
    resposta_fonte_id INTEGER,
    editada INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    respondida_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_perguntas_projeto ON perguntas_followup(projeto_id, status);

CREATE TABLE IF NOT EXISTS sugestoes_atualizacao (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    historia_id INTEGER REFERENCES historias(id) ON DELETE CASCADE,
    -- confirmacao | complementacao | modificacao | contradicao | nova_necessidade (ANALISE_IMPACTO_FONTES);
    -- complementa | contradiz | novo_requisito: sugestões gravadas antes do Milestone 3
    tipo TEXT NOT NULL CHECK (tipo IN ('complementa', 'contradiz', 'novo_requisito', 'confirmacao', 'complementacao', 'modificacao', 'contradicao', 'nova_necessidade', 'revisao_criterios')),
    justificativa TEXT NOT NULL,
    conteudo_atual TEXT,
    conteudo_proposto TEXT NOT NULL,
    evidencias TEXT NOT NULL DEFAULT '[]',
    fontes TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    editada INTEGER NOT NULL DEFAULT 0,
    decidido_por TEXT,
    decidido_em TEXT,
    versao_aplicada INTEGER,
    historia_criada_id INTEGER,
    job_id TEXT,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    versao_base INTEGER,
    detalhes TEXT NOT NULL DEFAULT '{}',
    motivo_decisao TEXT,
    -- O que a IA propôs, copiado na primeira edição do analista (NULL se nunca editada: o original é conteudo_proposto)
    conteudo_proposto_original TEXT
);
CREATE INDEX IF NOT EXISTS ix_sugestoes_projeto ON sugestoes_atualizacao(projeto_id, status);

-- Análise das fontes: como a IA (ou o analista) entendeu a reunião. Uma por geração de histórias.
CREATE TABLE IF NOT EXISTS analises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    job_id TEXT,
    origem TEXT NOT NULL CHECK (origem IN ('ia', 'manual')),
    sistema TEXT,
    fontes TEXT NOT NULL DEFAULT '[]',
    revisada INTEGER NOT NULL DEFAULT 0,
    revisada_por TEXT,
    revisada_em TEXT,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_analises_projeto ON analises(projeto_id, id);

CREATE TABLE IF NOT EXISTS itens_analise (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analise_id INTEGER NOT NULL REFERENCES analises(id) ON DELETE CASCADE,
    tipo TEXT NOT NULL CHECK (tipo IN ('participante', 'usuario', 'requisito_negocio', 'funcionalidade', 'termo', 'fora_de_escopo')),
    codigo TEXT,
    texto TEXT NOT NULL,
    complemento TEXT,
    referencias TEXT NOT NULL DEFAULT '[]',
    evidencias TEXT NOT NULL DEFAULT '[]',
    historia_ids TEXT NOT NULL DEFAULT '[]',
    origem TEXT NOT NULL CHECK (origem IN ('ia', 'manual')),
    editado INTEGER NOT NULL DEFAULT 0,
    posicao INTEGER NOT NULL,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_itens_analise ON itens_analise(analise_id, posicao);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    projeto_id INTEGER NOT NULL REFERENCES projetos(id) ON DELETE CASCADE,
    tipo TEXT NOT NULL,
    status TEXT NOT NULL,
    parametros TEXT NOT NULL DEFAULT '{}',
    resultado TEXT,
    mensagem_erro TEXT,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    concluido_em TEXT
);

-- Registro de uso para o estudo de caso. Sem conteúdo: só ids, tipos, rotas, status e durações.
-- Sem FK de propósito: o registro precisa sobreviver à exclusão do projeto ou das entidades.
CREATE TABLE IF NOT EXISTS eventos_uso (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo TEXT NOT NULL,            -- 'requisicao' | 'historia_status' | 'exclusao'
    usuario_id INTEGER,
    responsavel TEXT,              -- mesmo valor de get_actor (o relatório anonimiza)
    projeto_id INTEGER,
    entidade TEXT,                 -- ex.: 'historia', 'documento', 'audio', 'analise', 'item_analise', 'projeto'
    entidade_id TEXT,
    metodo TEXT,                   -- só para 'requisicao'
    rota TEXT,                     -- molde da rota, ex.: /api/v1/historias/{historia_id}/criterios/gerar
    status_http INTEGER,
    duracao_ms INTEGER,
    detalhes TEXT NOT NULL DEFAULT '{}',   -- JSON sem conteúdo
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_eventos_uso_projeto ON eventos_uso(projeto_id, criado_em);
CREATE INDEX IF NOT EXISTS ix_eventos_uso_usuario ON eventos_uso(usuario_id, criado_em);
