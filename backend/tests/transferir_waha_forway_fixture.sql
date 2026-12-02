CREATE TABLE empresas (id integer PRIMARY KEY, status text NOT NULL);
CREATE TABLE conexoes_canais (
    id integer PRIMARY KEY, empresa_id integer NOT NULL REFERENCES empresas,
    especialista_id integer, nome_conexao varchar(100), sessao_waha varchar(120) UNIQUE,
    canal varchar(50) DEFAULT 'whatsapp', provedor varchar(50) DEFAULT 'waha',
    ativo boolean DEFAULT true, gerenciada_crm boolean DEFAULT true,
    sofia_institucional boolean DEFAULT false, sofia_ativa boolean DEFAULT false,
    operacao_suspensa boolean DEFAULT false, pareamento_waha_pendente boolean DEFAULT false,
    UNIQUE (empresa_id, id)
);
CREATE TABLE conversas (
    id integer PRIMARY KEY, empresa_id integer, conexao_canal_id integer, identificador text,
    humano_assumiu boolean, etapa text, status_atendimento text,
    UNIQUE (empresa_id, id),
    FOREIGN KEY (empresa_id, conexao_canal_id) REFERENCES conexoes_canais (empresa_id, id)
);
CREATE TABLE mensagens (
    id integer PRIMARY KEY, empresa_id integer, conexao_canal_id integer, conversa_id integer,
    sessao_waha text, mensagem_id_waha text, status_processamento text DEFAULT 'concluida',
    status_envio text, midia_url text,
    FOREIGN KEY (empresa_id, conexao_canal_id) REFERENCES conexoes_canais (empresa_id, id),
    FOREIGN KEY (empresa_id, conversa_id) REFERENCES conversas (empresa_id, id)
);
CREATE TABLE followup_agendamentos (empresa_id integer, conversa_id integer, status text);
CREATE TABLE leads (id integer, empresa_id integer, conversa_id integer, entrada_followup_em timestamptz, status text);
CREATE TABLE waha_capacidade (
    sessao_crm text PRIMARY KEY, conexao_id integer UNIQUE REFERENCES conexoes_canais ON DELETE RESTRICT
);
CREATE TABLE waha_numeros_verificados (
    conexao_id integer UNIQUE REFERENCES conexoes_canais ON DELETE RESTRICT, numero_e164 text UNIQUE
);
CREATE TABLE central_eventos_mensagem_pendentes (
    conexao_id integer REFERENCES conexoes_canais ON DELETE CASCADE,
    alvo text, chave text, corpo text, PRIMARY KEY (conexao_id, alvo, chave)
);
CREATE TABLE central_ack_pendente (
    conexao_id integer REFERENCES conexoes_canais ON DELETE CASCADE, sessao text, empresa_id integer
);
CREATE TABLE central_sync_midias (
    conexao_id integer REFERENCES conexoes_canais ON DELETE CASCADE, sessao text, concluido boolean
);
CREATE TABLE central_sync_noweb (
    conexao_id integer PRIMARY KEY REFERENCES conexoes_canais ON DELETE CASCADE,
    empresa_id integer, sessao text, cursor jsonb, executar_em timestamptz DEFAULT now()
);

INSERT INTO empresas VALUES (1, 'ativa'), (2, 'ativa');
INSERT INTO conexoes_canais (id, empresa_id, especialista_id, nome_conexao, sessao_waha)
VALUES (6, 1, 6, 'WhatsApp - Paulo', 'orion-waha:piloto_b:default'),
       (7, 1, NULL, 'Teste WEBJS', 'orion-waha:piloto_a:default'),
       (8, 2, 8, 'Outra empresa', 'orion-waha:outra:default'),
       (9, 1, NULL, 'Institucional', 'institucional');
UPDATE conexoes_canais SET sofia_institucional = true, sofia_ativa = true WHERE id = 9;
UPDATE conexoes_canais SET operacao_suspensa = true, pareamento_waha_pendente = true WHERE id = 7;
INSERT INTO waha_capacidade SELECT sessao_waha, id FROM conexoes_canais WHERE id IN (6, 7, 8);
INSERT INTO waha_numeros_verificados VALUES (6, '+15550000006');
INSERT INTO conversas (id, empresa_id, conexao_canal_id, identificador) VALUES (60, 1, 6, '15550000100@c.us');
INSERT INTO mensagens
VALUES (600, 1, 6, 60, 'orion-waha:piloto_b:default', 'false_15550000100@s.whatsapp.net_X',
        'concluida', 'lida_waha', 'midia-fixture');
INSERT INTO central_sync_noweb VALUES (6, 1, 'orion-waha:piloto_b:default', '{"posicao":123}');
INSERT INTO central_sync_midias VALUES (6, 'orion-waha:piloto_b:default', true);

CREATE FUNCTION exigir(condicao boolean, motivo text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF condicao IS DISTINCT FROM true THEN RAISE EXCEPTION '%', motivo; END IF;
END $$;

-- Simula somente a fronteira externa: alias autenticado, estado e identidade da conta.
CREATE TABLE waha_simulada (alias text PRIMARY KEY, estado text, numero text);
INSERT INTO waha_simulada VALUES
    ('orion-waha:piloto_a:default', 'SCAN_QR_CODE', NULL),
    ('orion-waha:piloto_b:default', 'WORKING', '+15550000006');
CREATE FUNCTION evento_simulado(origem text) RETURNS integer LANGUAGE sql AS $$
    SELECT id FROM conexoes_canais WHERE sessao_waha = origem AND ativo AND NOT operacao_suspensa;
$$;
CREATE FUNCTION confirmar_simulado(origem text) RETURNS boolean LANGUAGE sql AS $$
    WITH confirmado AS (
        UPDATE conexoes_canais c SET operacao_suspensa = false, pareamento_waha_pendente = false
        FROM waha_simulada w, waha_numeros_verificados n
        WHERE c.id = n.conexao_id AND c.sessao_waha = origem AND c.pareamento_waha_pendente
          AND w.alias = origem AND w.estado = 'WORKING' AND w.numero = n.numero_e164
        RETURNING c.id
    )
    SELECT EXISTS (SELECT FROM confirmado);
$$;
