"""Consultas e regras de análise do Follow-up por empresa."""

from database.db import conectar
from services.followup_configuracoes_service import validar_acesso_configuracoes_followup


BASE = """
WITH base AS (
    SELECT a.id, a.lead_id, a.modalidade, a.status, a.agendado_para, a.enviado_em,
           a.agendado_para AT TIME ZONE %(fuso)s AS local_agendado,
           COALESCE(NULLIF(BTRIM(cl.nome), ''), c.nome) AS cliente,
           COALESCE(e.nome, NULLIF(l.responsavel, 'Não atribuído'), 'Sem responsável') AS vendedor,
           COALESCE(NULLIF(LOWER(BTRIM(l.temperatura)), ''), 'não classificada') AS temperatura,
           resposta.em AS resposta_em
    FROM followup_agendamentos a
    JOIN leads l ON l.empresa_id=a.empresa_id AND l.id=a.lead_id
    LEFT JOIN conversas c ON c.empresa_id=a.empresa_id AND c.id=a.conversa_id
    LEFT JOIN clientes cl ON cl.empresa_id=a.empresa_id AND cl.id=COALESCE(c.cliente_id,l.cliente_id)
    LEFT JOIN especialistas e ON e.empresa_id=a.empresa_id AND e.id=COALESCE(l.especialista_id,c.especialista_id)
    LEFT JOIN LATERAL (
        SELECT MIN(m.criado_em AT TIME ZONE 'UTC') AS em
        FROM mensagens m
        WHERE a.status='enviado' AND m.empresa_id=a.empresa_id AND m.conversa_id=a.conversa_id
          AND m.from_me IS FALSE AND m.remetente='cliente'
          AND (m.criado_em AT TIME ZONE 'UTC') > a.enviado_em
          AND (m.criado_em AT TIME ZONE 'UTC') <= %(apurado)s
          AND NOT EXISTS (
              SELECT 1 FROM followup_agendamentos p
              WHERE p.empresa_id=a.empresa_id AND p.conversa_id=a.conversa_id AND p.status='enviado'
                AND (p.enviado_em,p.id) > (a.enviado_em,a.id)
                AND p.enviado_em <= (m.criado_em AT TIME ZONE 'UTC')
          )
    ) resposta ON true
    WHERE a.empresa_id=%(empresa)s
      AND (%(inicio)s::date IS NULL OR a.agendado_para >= (%(inicio)s::date::timestamp AT TIME ZONE %(fuso)s))
      AND (%(fim)s::date IS NULL OR a.agendado_para < ((%(fim)s::date + 1)::timestamp AT TIME ZONE %(fuso)s))
), filtrado AS (
    SELECT * FROM base
    WHERE (%(vendedor)s IS NULL OR vendedor=%(vendedor)s)
      AND (%(temperatura)s IS NULL OR temperatura=%(temperatura)s)
      AND (%(modalidade)s IS NULL OR modalidade=%(modalidade)s)
)
"""

INDICADORES = """
    COUNT(*) AS agendamentos,
    COUNT(*) FILTER (WHERE status='enviado') AS enviados,
    COUNT(*) FILTER (WHERE status='cancelado') AS cancelados,
    COUNT(*) FILTER (WHERE status='falha') AS falhas,
    COUNT(*) FILTER (WHERE status='inconclusivo') AS inconclusivos,
    COUNT(*) FILTER (WHERE status IN ('pendente','processando','pausado')) AS em_aberto,
    COUNT(DISTINCT lead_id) FILTER (WHERE status='enviado') AS leads_contatados,
    COUNT(DISTINCT lead_id) FILTER (WHERE resposta_em IS NOT NULL) AS recuperados,
    COUNT(DISTINCT lead_id) FILTER (WHERE resposta_em IS NOT NULL)::float
        / NULLIF(COUNT(DISTINCT lead_id) FILTER (WHERE status='enviado'),0) AS taxa
"""


def _linhas(cursor):
    colunas = [coluna.name for coluna in cursor.description]
    return [dict(zip(colunas, linha)) for linha in cursor.fetchall()]


def vendedores_analise(*, empresa_id, nivel, empresa_login_id):
    validar_acesso_configuracoes_followup(empresa_id=empresa_id, nivel=nivel, empresa_login_id=empresa_login_id)
    conn = conectar()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT nome FROM especialistas WHERE empresa_id=%s AND nome IS NOT NULL
                UNION SELECT responsavel FROM leads
                    WHERE empresa_id=%s AND responsavel IS NOT NULL AND responsavel <> 'Não atribuído'
                ORDER BY 1
            """, (empresa_id, empresa_id))
            return [nome for nome, in cursor.fetchall()] + ["Sem responsável"]
    finally:
        conn.close()


def analisar_followup(*, empresa_id, nivel, empresa_login_id, periodo, fuso, apurado, unidade,
                     vendedor=None, temperatura=None, modalidade=None, detalhes=False, somente_totais=False):
    validar_acesso_configuracoes_followup(empresa_id=empresa_id, nivel=nivel, empresa_login_id=empresa_login_id)
    if unidade not in {"day", "week", "month", "year"}:
        raise ValueError("Agrupamento inválido.")
    params = dict(empresa=empresa_id, inicio=periodo[0], fim=periodo[1], fuso=fuso, apurado=apurado,
                  unidade=unidade, vendedor=vendedor, temperatura=temperatura, modalidade=modalidade)
    conn = conectar()
    try:
        conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with conn.cursor() as cursor:
            cursor.execute(BASE + "SELECT " + INDICADORES + " FROM filtrado", params)
            totais = _linhas(cursor)[0]
            if somente_totais:
                return {"totais": totais, "serie": [], "vendedores": [], "detalhes": []}
            cursor.execute(BASE + """
                SELECT date_trunc(%(unidade)s,local_agendado)::date AS periodo,
            """ + INDICADORES + " FROM filtrado GROUP BY 1 ORDER BY 1", params)
            serie = _linhas(cursor)
            cursor.execute(BASE + "SELECT vendedor," + INDICADORES +
                           " FROM filtrado GROUP BY vendedor ORDER BY enviados DESC,vendedor", params)
            vendedores = _linhas(cursor)
            linhas = []
            if detalhes:
                cursor.execute(BASE + "SELECT * FROM filtrado ORDER BY agendado_para,id", params)
                linhas = _linhas(cursor)
        return dict(totais=totais, serie=serie, vendedores=vendedores, detalhes=linhas)
    finally:
        conn.close()
