BEGIN;

ALTER TABLE empresa_atendimento_config
    ADD COLUMN notificacao_leads_modo varchar(16) NOT NULL DEFAULT 'desativado',
    ADD COLUMN notificacao_leads_temperaturas json NOT NULL DEFAULT '[]',
    ADD COLUMN notificacao_leads_ativada_em timestamptz,
    ADD COLUMN notificacao_destino_personalizado boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT ck_config_notificacao_leads_modo
        CHECK (notificacao_leads_modo IN ('desativado', 'todas', 'temperaturas'));

CREATE TABLE notificacoes_comerciais (
    id serial PRIMARY KEY,
    empresa_id integer NOT NULL,
    lead_id integer NOT NULL,
    conexao_id integer NOT NULL,
    sessao varchar(120) NOT NULL,
    chave varchar(100) NOT NULL,
    tipo varchar(20) NOT NULL,
    estado varchar(16) NOT NULL DEFAULT 'pendente',
    temperatura varchar(10),
    texto text NOT NULL,
    destinatario varchar(80),
    waha_id varchar(180),
    ack integer,
    criado_em timestamptz NOT NULL DEFAULT now(),
    disponivel_em timestamptz NOT NULL DEFAULT now(),
    iniciado_em timestamptz,
    entregue_em timestamptz,
    motivo varchar(60),
    CONSTRAINT uq_notificacao_comercial_evento UNIQUE (empresa_id, chave),
    CONSTRAINT uq_notificacao_comercial_waha UNIQUE (empresa_id, conexao_id, sessao, waha_id),
    FOREIGN KEY (empresa_id, lead_id) REFERENCES leads (empresa_id, id),
    FOREIGN KEY (empresa_id, conexao_id) REFERENCES conexoes_canais (empresa_id, id),
    CONSTRAINT ck_notificacao_tipo CHECK (tipo IN ('nova_lead', 'encaminhamento', 'pedido_humano')),
    CONSTRAINT ck_notificacao_estado
        CHECK (estado IN ('pendente', 'enviando', 'aceita', 'entregue', 'falha', 'inconclusiva', 'cancelada'))
);

CREATE INDEX ix_notificacao_comercial_fila ON notificacoes_comerciais (estado, disponivel_em, id);

CREATE TABLE notificacoes_comerciais_tentativas (
    id serial PRIMARY KEY,
    notificacao_id integer NOT NULL REFERENCES notificacoes_comerciais (id),
    numero integer NOT NULL,
    destinatario varchar(80) NOT NULL,
    iniciada_em timestamptz NOT NULL DEFAULT now(),
    finalizada_em timestamptz,
    http_status integer,
    waha_id varchar(180),
    resultado varchar(60),
    CONSTRAINT uq_notificacao_comercial_tentativa UNIQUE (notificacao_id, numero)
);

COMMIT;
