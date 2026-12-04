\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '20s';
SELECT set_config('orion.chamado_liberacao', :'chamado', true) AS chamado_config,
       set_config('orion.operador_liberacao', :'operador', true) AS operador_config
\gset

DO $$
DECLARE
    origem constant text := 'orion-waha:piloto_b:default';
    destino constant text := 'orion-waha:piloto_a:default';
BEGIN
    PERFORM 1 FROM public.conversas
    WHERE empresa_id = 1 AND id = 118 AND conexao_canal_id = 6 AND canal = 'whatsapp'
    FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Conversa 118 fora do escopo esperado'; END IF;

    PERFORM 1 FROM public.conexoes_canais c
    JOIN public.waha_numeros_verificados n ON n.conexao_id = c.id
    WHERE c.empresa_id = 1 AND c.id = 6 AND c.sessao_waha = destino
      AND c.canal = 'whatsapp' AND c.provedor = 'waha'
      AND c.ativo AND NOT c.operacao_suspensa AND NOT c.pareamento_waha_pendente
      AND NOT c.sofia_ativa AND NOT c.sofia_institucional
    FOR UPDATE OF c, n;
    IF NOT FOUND THEN RAISE EXCEPTION 'Piloto A nao esta ativo e verificado para a conexao 6'; END IF;

    PERFORM 1 FROM public.mensagens
    WHERE empresa_id = 1 AND conversa_id = 118 AND id = 3604 AND conexao_canal_id = 6
      AND sessao_waha = origem AND remetente = 'humano' AND from_me IS TRUE
      AND status_envio = 'timeout_envio_inconclusivo' AND status_processamento = 'processando'
      AND mensagem_id_waha IS NULL AND mensagem_id_externo IS NOT NULL AND midia_tipo = 'image/png'
    FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Mensagem 3604 divergiu do inventario; confira os metadados'; END IF;

    INSERT INTO public.central_liberacoes_envio (
        empresa_id, conversa_id, mensagem_id, conexao_id, sessao_origem, sessao_destino, chamado, operador
    ) VALUES (1, 118, 3604, 6, origem, destino,
              current_setting('orion.chamado_liberacao'), current_setting('orion.operador_liberacao'))
    ON CONFLICT (empresa_id, conversa_id, mensagem_id) DO NOTHING;
    IF NOT FOUND AND NOT EXISTS (
        SELECT FROM public.central_liberacoes_envio
        WHERE empresa_id = 1 AND conversa_id = 118 AND mensagem_id = 3604
          AND conexao_id = 6 AND sessao_origem = origem AND sessao_destino = destino
    ) THEN RAISE EXCEPTION 'Auditoria existente diverge; revisar antes de executar novamente'; END IF;
END
$$;

SELECT empresa_id, conversa_id, mensagem_id, conexao_id, chamado, operador, papel_banco, liberado_em
FROM public.central_liberacoes_envio WHERE empresa_id = 1 AND conversa_id = 118 AND mensagem_id = 3604;
COMMIT;
