BEGIN;

ALTER TABLE conversas ADD COLUMN IF NOT EXISTS followup_descadastrado_em timestamptz;

ALTER TABLE followup_agendamentos
    ADD COLUMN IF NOT EXISTS modalidade varchar(12) NOT NULL DEFAULT 'automatico',
    ADD COLUMN IF NOT EXISTS sequencia_id varchar(32) NOT NULL DEFAULT 'automatico',
    ADD COLUMN IF NOT EXISTS plano_manual json,
    ADD COLUMN IF NOT EXISTS operador_manual_id integer,
    ADD COLUMN IF NOT EXISTS conexao_manual_id integer;

ALTER TABLE followup_agendamentos DROP CONSTRAINT IF EXISTS uq_followup_empresa_lead_tentativa;
ALTER TABLE followup_agendamentos ADD CONSTRAINT uq_followup_empresa_lead_sequencia_tentativa
    UNIQUE (empresa_id, lead_id, sequencia_id, numero_tentativa);
ALTER TABLE followup_agendamentos ADD CONSTRAINT ck_followup_modalidade
    CHECK (modalidade IN ('automatico', 'manual'));
CREATE UNIQUE INDEX ux_followup_lead_em_execucao ON followup_agendamentos (empresa_id, lead_id)
    WHERE status IN ('pendente', 'processando');

COMMIT;
