BEGIN;

SET LOCAL lock_timeout = '5s';
LOCK TABLE conversas IN ACCESS EXCLUSIVE MODE;

CREATE UNIQUE INDEX IF NOT EXISTS uq_conversas_identidade_conexao
    ON conversas (empresa_id, identificador, canal, conexao_canal_id)
    WHERE conexao_canal_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_conversas_identidade_legada
    ON conversas (empresa_id, identificador, canal)
    WHERE conexao_canal_id IS NULL;

DO $$
DECLARE
    substitutas integer;
BEGIN
    SELECT count(*) INTO substitutas
    FROM pg_index i
    JOIN pg_class idx ON idx.oid = i.indexrelid
    WHERE i.indrelid = 'conversas'::regclass AND i.indisunique AND i.indisvalid AND i.indisready
      AND (
          (idx.relname = 'uq_conversas_identidade_conexao'
           AND pg_get_indexdef(i.indexrelid) LIKE '% USING btree (empresa_id, identificador, canal, conexao_canal_id) WHERE (conexao_canal_id IS NOT NULL)')
          OR
          (idx.relname = 'uq_conversas_identidade_legada'
           AND pg_get_indexdef(i.indexrelid) LIKE '% USING btree (empresa_id, identificador, canal) WHERE (conexao_canal_id IS NULL)')
      );
    IF substitutas <> 2 THEN
        RAISE EXCEPTION 'Indices substitutos de conversas ausentes ou divergentes';
    END IF;
END
$$;

ALTER TABLE conversas DROP CONSTRAINT IF EXISTS conversas_empresa_id_identificador_canal_key;

COMMIT;
