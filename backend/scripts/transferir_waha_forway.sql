\set ON_ERROR_STOP on
\if :{?mensagens_revisadas}
\else
\set mensagens_revisadas ''
\endif
SELECT :'acao' IN ('suspender_b', 'suspender_a', 'transferir', 'reverter') AS valida
\gset
\if :valida
\else
DO $$ BEGIN RAISE EXCEPTION 'Acao invalida'; END $$;
\endif

BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL row_security = off;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SELECT set_config('orion.transferencia_acao', :'acao', true);
SELECT length(set_config('orion.mensagens_revisadas', :'mensagens_revisadas', true));

DO $$
DECLARE
    a constant text := 'orion-waha:piloto_a:default';
    b constant text := 'orion-waha:piloto_b:default';
    acao text := current_setting('orion.transferencia_acao');
    origem text := CASE WHEN acao IN ('suspender_b', 'transferir') THEN b ELSE a END;
    destino text := CASE WHEN origem = b THEN a ELSE b END;
    comercial record;
    teste record;
    fk record;
    existe boolean;
    conversas bigint;
    mensagens bigint;
    revisadas text[] := string_to_array(current_setting('orion.mensagens_revisadas'), ',');
    pendentes text[];
BEGIN
    -- Mesma ordem do cadastro: empresa antes da capacidade.
    PERFORM 1 FROM public.empresas WHERE id = 1 AND status = 'ativa' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Forway indisponivel'; END IF;
    PERFORM 1 FROM public.conexoes_canais WHERE id IN (6, 7) ORDER BY id FOR UPDATE;
    PERFORM 1 FROM public.waha_capacidade WHERE sessao_crm IN (a, b) ORDER BY sessao_crm FOR UPDATE;
    SELECT empresa_id, especialista_id, sessao_waha, canal, provedor, ativo, gerenciada_crm,
           sofia_institucional, sofia_ativa, operacao_suspensa, pareamento_waha_pendente
    INTO comercial FROM public.conexoes_canais WHERE id = 6;
    IF NOT FOUND OR (comercial.empresa_id, comercial.especialista_id, comercial.sessao_waha,
                     comercial.canal, comercial.provedor, comercial.ativo,
                     comercial.gerenciada_crm, comercial.sofia_institucional, comercial.sofia_ativa)
        IS DISTINCT FROM (1, 6, origem::varchar, 'whatsapp'::varchar, 'waha'::varchar, true, true, false, false)
    THEN RAISE EXCEPTION 'Identidade ou estado da conexao #6 divergiu'; END IF;
    PERFORM 1 FROM public.waha_numeros_verificados WHERE conexao_id = 6 FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Numero verificado da #6 ausente'; END IF;
    IF (SELECT conexao_id FROM public.waha_capacidade WHERE sessao_crm = origem) IS DISTINCT FROM 6
    THEN RAISE EXCEPTION 'Reserva de origem divergiu'; END IF;

    IF acao IN ('suspender_b', 'suspender_a') THEN
        UPDATE public.conexoes_canais SET operacao_suspensa = true, pareamento_waha_pendente = false
        WHERE id = 6 AND empresa_id = 1;
        RAISE NOTICE 'Conexao #6 suspensa em %, transacao %', origem, pg_current_xact_id();
        RETURN;
    END IF;
    IF comercial.operacao_suspensa IS DISTINCT FROM true OR comercial.pareamento_waha_pendente IS DISTINCT FROM false
    THEN RAISE EXCEPTION 'Suspenda a origem e drene o processamento antes da troca'; END IF;

    IF acao = 'reverter' AND (
          EXISTS (SELECT FROM public.central_eventos_mensagem_pendentes WHERE conexao_id = 6 AND NOT congelado)
          OR EXISTS (SELECT FROM public.central_ack_pendente WHERE conexao_id = 6 AND sessao = a)
          OR EXISTS (SELECT FROM public.central_sync_midias WHERE conexao_id = 6 AND sessao = a AND NOT concluido)
       ) THEN RAISE EXCEPTION 'Trabalho pendente no piloto A: reconciliar antes de reverter'; END IF;

    SELECT COALESCE(array_agg(item ORDER BY item), ARRAY[]::text[])
    INTO pendentes
    FROM (
           SELECT CASE WHEN m.sessao_waha IS NULL OR m.sessao_waha = b
                       THEN m.id::text || ':' || m.xmin::text ELSE 'sessao_divergente' END AS item
           FROM public.mensagens m
           LEFT JOIN public.conversas c ON c.id = m.conversa_id AND c.empresa_id = m.empresa_id
           WHERE m.empresa_id = 1 AND (m.conexao_canal_id = 6 OR c.conexao_canal_id = 6)
             AND (m.status_processamento IN ('recebida', 'processando')
                  OR m.status_envio = 'timeout_envio_inconclusivo')
           FOR UPDATE OF m
    ) fila;
    IF EXISTS (SELECT FROM unnest(revisadas) AS r(item) WHERE item !~ '^[1-9][0-9]*:[0-9]+$')
       OR pendentes IS DISTINCT FROM ARRAY(SELECT item FROM unnest(revisadas) AS r(item) ORDER BY item)
    THEN RAISE EXCEPTION 'Mensagens pendentes divergem da revisao por ID e xmin da #6'; END IF;

    IF EXISTS (
           SELECT FROM public.followup_agendamentos f JOIN public.conversas c
                ON c.id = f.conversa_id AND c.empresa_id = f.empresa_id
           WHERE f.empresa_id = 1 AND c.conexao_canal_id = 6
             AND f.status IN ('pendente', 'processando', 'inconclusivo')
       )
    THEN RAISE EXCEPTION 'Follow-up pendente na #6: reconciliar antes de trocar'; END IF;
    IF EXISTS (
        SELECT FROM public.leads l JOIN public.conversas c
          ON c.id = l.conversa_id AND c.empresa_id = l.empresa_id
        WHERE l.empresa_id = 1 AND c.conexao_canal_id = 6
          AND l.entrada_followup_em IS NOT NULL
          AND l.status IN ('Em atendimento', 'Aguardando resposta')
          AND c.humano_assumiu IS NOT TRUE
          AND COALESCE(c.etapa, '') NOT IN ('aguardando_humano', 'encaminhar', 'finalizado')
          AND COALESCE(c.status_atendimento, '') NOT IN (
              'aguardando_humano', 'aguardando_atendimento_humano', 'em_atendimento_humano', 'finalizado'
          )
    ) THEN RAISE EXCEPTION 'Lead historico da #6 pode voltar a agendar Follow-up'; END IF;

    IF acao = 'transferir' THEN
        IF NOT EXISTS (
            SELECT FROM pg_constraint
            WHERE conrelid = 'public.central_eventos_mensagem_pendentes'::regclass
              AND contype = 'p'
              AND pg_get_constraintdef(oid) = 'PRIMARY KEY (conexao_id, alvo, chave, congelado)'
        ) THEN RAISE EXCEPTION 'Finalize a instalacao da chave de eventos antes da transferencia'; END IF;
        SELECT empresa_id, nome_conexao, sessao_waha, canal, provedor, ativo, gerenciada_crm,
               sofia_institucional, sofia_ativa, operacao_suspensa, pareamento_waha_pendente
        INTO teste FROM public.conexoes_canais WHERE id = 7;
        IF NOT FOUND OR (teste.empresa_id, teste.nome_conexao, teste.sessao_waha, teste.canal, teste.provedor,
                         teste.ativo, teste.gerenciada_crm, teste.sofia_institucional, teste.sofia_ativa,
                         teste.operacao_suspensa, teste.pareamento_waha_pendente)
            IS DISTINCT FROM (1, 'Teste WEBJS'::varchar, a::varchar, 'whatsapp'::varchar, 'waha'::varchar,
                              true, true, false, false, true, true)
           OR (SELECT conexao_id FROM public.waha_capacidade WHERE sessao_crm = a) IS DISTINCT FROM 7
        THEN RAISE EXCEPTION 'Identidade, estado ou reserva da conexao #7 divergiu'; END IF;

        -- Inspeciona inclusive FKs com CASCADE e chaves compostas, para impedir exclusao indireta.
        FOR fk IN
            SELECT c.conrelid::regclass AS tabela, c.conname,
                   string_agg(format('d.%I = t.%I', origem.attname, alvo.attname), ' AND ') AS vinculo
            FROM pg_constraint c
            CROSS JOIN LATERAL unnest(c.conkey, c.confkey) AS k(dependente, referencia)
            JOIN pg_attribute origem ON origem.attrelid = c.conrelid AND origem.attnum = k.dependente
            JOIN pg_attribute alvo ON alvo.attrelid = c.confrelid AND alvo.attnum = k.referencia
            WHERE c.contype = 'f' AND c.confrelid = 'public.conexoes_canais'::regclass
              AND c.conrelid <> 'public.waha_capacidade'::regclass
            GROUP BY c.oid, c.conrelid, c.conname
        LOOP
            EXECUTE format('SELECT EXISTS (SELECT FROM %s d, public.conexoes_canais t WHERE t.id = 7 AND %s)',
                           fk.tabela, fk.vinculo) INTO existe;
            IF existe THEN RAISE EXCEPTION 'Dependencia da #7: % (%)', fk.tabela, fk.conname; END IF;
        END LOOP;
        IF EXISTS (SELECT FROM public.conversas WHERE conexao_canal_id = 7)
           OR EXISTS (SELECT FROM public.mensagens WHERE conexao_canal_id = 7 OR sessao_waha = a)
           OR EXISTS (SELECT FROM public.waha_numeros_verificados WHERE conexao_id = 7)
        THEN RAISE EXCEPTION 'Dados da #7 ou historico previo do piloto A'; END IF;

        IF EXISTS (SELECT FROM public.central_sync_noweb WHERE conexao_id = 6
                   AND (empresa_id, sessao) IS DISTINCT FROM (1, b))
        THEN RAISE EXCEPTION 'Cursor NOWEB da #6 divergiu'; END IF;
        -- O worker descarta cursores cujo alias diverge da conexao. Imobilize este ate a volta.
        UPDATE public.central_sync_noweb SET executar_em = 'infinity'
        WHERE conexao_id = 6 AND empresa_id = 1 AND sessao = b;
        UPDATE public.central_eventos_mensagem_pendentes SET congelado = true
        WHERE conexao_id = 6 AND NOT congelado;
        UPDATE public.central_ack_pendente SET congelado = true
        WHERE empresa_id = 1 AND conexao_id = 6 AND sessao = b AND NOT congelado;
        DELETE FROM public.waha_capacidade WHERE sessao_crm = b AND conexao_id = 6;
        UPDATE public.waha_capacidade SET conexao_id = 6 WHERE sessao_crm = a AND conexao_id = 7;
        IF NOT FOUND THEN RAISE EXCEPTION 'Reserva A nao transferida'; END IF;
        DELETE FROM public.conexoes_canais WHERE empresa_id = 1 AND id = 7;
        IF NOT FOUND THEN RAISE EXCEPTION 'Cadastro de teste #7 nao removido'; END IF;
        RAISE NOTICE 'Cadastro de teste removido: empresa 1, conexao 7, alias %', a;
    ELSE
        -- A vaga B foi retirada do catalogo durante o piloto. Conflitos abortam a reversao.
        IF EXISTS (SELECT FROM public.waha_capacidade WHERE sessao_crm = b)
           OR EXISTS (SELECT FROM public.conexoes_canais WHERE sessao_waha = b)
        THEN RAISE EXCEPTION 'Piloto B ocupado ou reinserido'; END IF;
        IF EXISTS (SELECT FROM public.central_sync_noweb WHERE conexao_id = 6
                   AND (empresa_id, sessao) IS DISTINCT FROM (1, b))
        THEN RAISE EXCEPTION 'Cursor NOWEB da #6 divergiu'; END IF;
        UPDATE public.central_sync_noweb SET executar_em = now()
        WHERE conexao_id = 6 AND empresa_id = 1 AND sessao = b AND executar_em = 'infinity';
        DELETE FROM public.waha_capacidade WHERE sessao_crm = a AND conexao_id = 6;
        INSERT INTO public.waha_capacidade (sessao_crm, conexao_id) VALUES (b, 6);
    END IF;

    UPDATE public.conexoes_canais SET sessao_waha = destino, pareamento_waha_pendente = true
    WHERE empresa_id = 1 AND id = 6;
    IF NOT FOUND THEN RAISE EXCEPTION 'Conexao #6 nao atualizada'; END IF;
    SELECT count(*) INTO conversas FROM public.conversas WHERE empresa_id = 1 AND conexao_canal_id = 6;
    SELECT count(*) INTO mensagens FROM public.mensagens m
    WHERE m.empresa_id = 1 AND (m.conexao_canal_id = 6 OR EXISTS (
        SELECT FROM public.conversas c WHERE c.id = m.conversa_id AND c.empresa_id = 1 AND c.conexao_canal_id = 6
    ));
    RAISE NOTICE 'Acao %, empresa 1, conexao 6, % -> %, conversas %, mensagens %, transacao %',
        acao, origem, destino, conversas, mensagens, pg_current_xact_id();
END
$$;
COMMIT;
