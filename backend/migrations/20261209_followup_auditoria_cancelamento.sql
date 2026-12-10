BEGIN;

ALTER TABLE followup_agendamentos
    ADD COLUMN IF NOT EXISTS cancelado_por_usuario_id INTEGER,
    ADD COLUMN IF NOT EXISTS motivo_cancelamento VARCHAR(100);

COMMENT ON COLUMN followup_agendamentos.cancelado_por_usuario_id
    IS 'Usuario responsavel pelo cancelamento manual.';

COMMENT ON COLUMN followup_agendamentos.motivo_cancelamento
    IS 'Motivo registrado para o cancelamento do follow-up.';

ALTER TABLE followup_agendamentos
    ADD COLUMN IF NOT EXISTS reagendado_por_usuario_id INTEGER,
    ADD COLUMN IF NOT EXISTS agendado_para_anterior TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS reagendado_em TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS quantidade_reagendamentos INTEGER
        NOT NULL DEFAULT 0;

COMMENT ON COLUMN followup_agendamentos.reagendado_por_usuario_id
    IS 'Usuario responsavel pelo ultimo reagendamento.';

COMMENT ON COLUMN followup_agendamentos.agendado_para_anterior
    IS 'Data programada antes do ultimo reagendamento.';

COMMENT ON COLUMN followup_agendamentos.reagendado_em
    IS 'Data e hora da ultima alteracao do agendamento.';

COMMENT ON COLUMN followup_agendamentos.quantidade_reagendamentos
    IS 'Quantidade de reagendamentos realizados.';

COMMIT;
