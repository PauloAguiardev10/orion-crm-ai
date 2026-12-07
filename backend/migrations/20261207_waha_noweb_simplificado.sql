BEGIN;

ALTER TABLE conexoes_canais
    ADD COLUMN IF NOT EXISTS noweb_simplificado boolean NOT NULL DEFAULT false;

COMMIT;
