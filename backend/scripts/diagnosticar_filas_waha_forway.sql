\set ON_ERROR_STOP on
BEGIN READ ONLY;
SET LOCAL statement_timeout = '30s';

-- O par id:xmin identifica a versao exata que a operacao revisou.
SELECT m.id || ':' || m.xmin::text AS revisao, m.conversa_id, m.remetente, m.from_me,
       m.sessao_waha, m.criado_em, m.processado_em, m.status_processamento, m.status_envio,
       m.mensagem_id_waha, m.mensagem_id_externo,
       CASE
           WHEN m.status_envio = 'timeout_envio_inconclusivo' THEN 'envio inconclusivo'
           WHEN m.status_envio IN ('aceito_waha','enviada_waha','entregue_waha','lida_waha','erro_waha')
               THEN 'resultado de transporte ja registrado'
           WHEN m.from_me IS FALSE AND m.remetente = 'cliente' THEN 'entrada registrada'
           WHEN m.from_me IS TRUE THEN 'saida sem resultado registrado'
           ELSE 'origem ainda nao demonstrada'
       END AS diagnostico
FROM public.mensagens m
JOIN public.conversas c ON c.empresa_id = m.empresa_id AND c.id = m.conversa_id
WHERE m.empresa_id = 1 AND (m.conexao_canal_id = 6 OR c.conexao_canal_id = 6)
  AND (m.status_processamento IN ('recebida','processando') OR m.status_envio = 'timeout_envio_inconclusivo')
ORDER BY m.id;

-- Correlacao exata e conservadora. Zero correspondencias inclui casos de alias
-- ainda por investigar. Mostrar candidatos nao confirma uma entrega.
SELECT p.mensagem_waha, p.ack, p.registrado_em,
       COALESCE((to_jsonb(p)->>'congelado')::boolean, false) AS congelado,
       count(m.id) AS candidatos_exatos,
       array_agg(m.id ORDER BY m.id) FILTER (WHERE m.id IS NOT NULL) AS mensagens,
       array_agg(m.status_envio ORDER BY m.id) FILTER (WHERE m.id IS NOT NULL) AS estados
FROM public.central_ack_pendente p
LEFT JOIN (
    SELECT m.id, m.empresa_id, m.sessao_waha, m.mensagem_id_waha, m.status_envio
    FROM public.mensagens m
    JOIN public.conversas c ON c.id = m.conversa_id AND c.empresa_id = m.empresa_id
    WHERE c.canal = 'whatsapp' AND c.conexao_canal_id = 6
      AND (m.conexao_canal_id = 6 OR m.conexao_canal_id IS NULL)
      AND m.from_me IS TRUE AND m.central_eventos->>'duplicada_de' IS NULL
) m ON m.empresa_id = p.empresa_id AND m.sessao_waha = p.sessao AND m.mensagem_id_waha = p.mensagem_waha
WHERE p.empresa_id = 1 AND p.conexao_id = 6 AND p.sessao = 'orion-waha:piloto_b:default'
GROUP BY p.mensagem_waha, p.ack, p.registrado_em, COALESCE((to_jsonb(p)->>'congelado')::boolean, false)
ORDER BY p.registrado_em, p.mensagem_waha;

SELECT p.alvo, p.chave, p.tipo, p.instante, p.registrado_em,
       COALESCE((to_jsonb(p)->>'congelado')::boolean, false) AS congelado,
       ARRAY(
          SELECT m.id FROM public.mensagens m
          JOIN public.conversas c ON c.id = m.conversa_id AND c.empresa_id = m.empresa_id
          WHERE m.empresa_id = 1 AND m.conexao_canal_id = 6 AND c.conexao_canal_id = 6
            AND m.sessao_waha = 'orion-waha:piloto_b:default' AND c.canal = 'whatsapp'
            AND c.identificador = split_part(p.alvo, '_', 2)
            AND (m.mensagem_id_waha = p.alvo OR m.mensagem_id_externo = p.alvo)
          ORDER BY m.id
       ) AS candidatos_piloto_b
FROM public.central_eventos_mensagem_pendentes p
JOIN public.conexoes_canais c ON c.id = p.conexao_id AND c.empresa_id = 1
WHERE p.conexao_id = 6
ORDER BY p.registrado_em, p.alvo, p.chave;

SELECT sessao, falhas, erro, count(*) AS midias_pendentes
FROM public.central_sync_midias
WHERE empresa_id = 1 AND conexao_id = 6 AND NOT concluido
GROUP BY sessao, falhas, erro
ORDER BY sessao, falhas, erro;

SELECT l.id AS lead_id, l.conversa_id, l.entrada_followup_em, l.status
FROM public.leads l JOIN public.conversas c
  ON c.id = l.conversa_id AND c.empresa_id = l.empresa_id
WHERE l.empresa_id = 1 AND c.conexao_canal_id = 6
  AND l.entrada_followup_em IS NOT NULL
  AND l.status IN ('Em atendimento', 'Aguardando resposta')
  AND c.humano_assumiu IS NOT TRUE
  AND COALESCE(c.etapa, '') NOT IN ('aguardando_humano', 'encaminhar', 'finalizado')
  AND COALESCE(c.status_atendimento, '') NOT IN (
      'aguardando_humano', 'aguardando_atendimento_humano', 'em_atendimento_humano', 'finalizado'
  )
ORDER BY l.id;

COMMIT;
