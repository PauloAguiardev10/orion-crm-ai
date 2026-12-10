BEGIN;

ALTER TABLE public.followup_agendamentos
    ADD COLUMN IF NOT EXISTS pausado_em TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS pausado_por_usuario_id INTEGER,
    ADD COLUMN IF NOT EXISTS retomado_em TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS retomado_por_usuario_id INTEGER,
    ADD COLUMN IF NOT EXISTS quantidade_pausas INTEGER
        NOT NULL DEFAULT 0;

ALTER TABLE public.followup_agendamentos
    DROP CONSTRAINT IF EXISTS ck_followup_status;

ALTER TABLE public.followup_agendamentos
    ADD CONSTRAINT ck_followup_status
    CHECK (
        status IN (
            'pendente',
            'processando',
            'pausado',
            'enviado',
            'cancelado',
            'falha',
            'inconclusivo'
        )
    );

DROP INDEX IF EXISTS public.ux_followup_lead_em_execucao;

CREATE UNIQUE INDEX ux_followup_lead_em_execucao
    ON public.followup_agendamentos (empresa_id, lead_id)
    WHERE status IN (
        'pendente',
        'processando',
        'pausado'
    );

COMMIT;
