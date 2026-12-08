import json
import re

from database.db import conectar


def carregar_empresa_atendimento_config(
    empresa_id: int,
):
    """
    Carrega os dados institucionais e operacionais utilizados
    no atendimento da Sofia para uma empresa espec?fica.

    Retorna None quando ainda n?o existir configura??o.
    """

    conn = conectar()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    id,
                    empresa_id,
                    descricao_empresa,
                    whatsapp_comercial,
                    email_comercial,
                    site,
                    instagram_url,
                    facebook_url,
                    horario_atendimento,
                    regiao_atendimento,
                    informacoes_comerciais,
                    observacoes_atendimento,
                    responsavel_leads,
                    whatsapp_notificacao,
                    email_notificacao,
                    notificacao_leads_modo,
                    notificacao_leads_temperaturas,
                    criado_em,
                    atualizado_em
                FROM empresa_atendimento_config
                WHERE empresa_id = %s
                """,
                (
                    int(empresa_id),
                ),
            )

            resultado = cursor.fetchone()

        if resultado is None:
            return None

        colunas = [
            "id",
            "empresa_id",
            "descricao_empresa",
            "whatsapp_comercial",
            "email_comercial",
            "site",
            "instagram_url",
            "facebook_url",
            "horario_atendimento",
            "regiao_atendimento",
            "informacoes_comerciais",
            "observacoes_atendimento",
            "responsavel_leads",
            "whatsapp_notificacao",
            "email_notificacao",
            "notificacao_leads_modo",
            "notificacao_leads_temperaturas",
            "criado_em",
            "atualizado_em",
        ]

        return dict(
            zip(
                colunas,
                resultado,
            )
        )

    finally:
        conn.close()


def salvar_empresa_atendimento_config(
    empresa_id: int,
    descricao_empresa=None,
    whatsapp_comercial=None,
    email_comercial=None,
    site=None,
    instagram_url=None,
    facebook_url=None,
    horario_atendimento=None,
    regiao_atendimento=None,
    informacoes_comerciais=None,
    observacoes_atendimento=None,
    responsavel_leads=None,
    whatsapp_notificacao=None,
    email_notificacao=None,
    *, nivel, empresa_login_id, modo, temperaturas,
):
    """
    Cria ou atualiza a ficha de atendimento da empresa.

    Esta fun??o grava somente dados institucionais e operacionais.
    Nenhuma configura??o comportamental da Sofia ? alterada aqui.
    """

    conn = conectar()

    try:
        with conn.cursor() as cursor:
            _exigir_admin(cursor, empresa_id, nivel, empresa_login_id)
            cursor.execute(
                """
                INSERT INTO empresa_atendimento_config (
                    empresa_id,
                    descricao_empresa,
                    whatsapp_comercial,
                    email_comercial,
                    site,
                    instagram_url,
                    facebook_url,
                    horario_atendimento,
                    regiao_atendimento,
                    informacoes_comerciais,
                    observacoes_atendimento,
                    responsavel_leads,
                    email_notificacao
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (empresa_id)
                DO UPDATE SET
                    descricao_empresa = EXCLUDED.descricao_empresa,
                    whatsapp_comercial = EXCLUDED.whatsapp_comercial,
                    email_comercial = EXCLUDED.email_comercial,
                    site = EXCLUDED.site,
                    instagram_url = EXCLUDED.instagram_url,
                    facebook_url = EXCLUDED.facebook_url,
                    horario_atendimento = EXCLUDED.horario_atendimento,
                    regiao_atendimento = EXCLUDED.regiao_atendimento,
                    informacoes_comerciais = EXCLUDED.informacoes_comerciais,
                    observacoes_atendimento = EXCLUDED.observacoes_atendimento,
                    responsavel_leads = EXCLUDED.responsavel_leads,
                    email_notificacao = EXCLUDED.email_notificacao,
                    atualizado_em = CURRENT_TIMESTAMP
                """,
                (
                    int(empresa_id),
                    descricao_empresa,
                    whatsapp_comercial,
                    email_comercial,
                    site,
                    instagram_url,
                    facebook_url,
                    horario_atendimento,
                    regiao_atendimento,
                    informacoes_comerciais,
                    observacoes_atendimento,
                    responsavel_leads,
                    email_notificacao,
                ),
            )
            _gravar_notificacao(cursor, empresa_id, whatsapp_notificacao, modo, temperaturas)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def _exigir_admin(cursor, empresa_id, nivel, empresa_login_id):
    cursor.execute(
        """
        SELECT 1 FROM empresas WHERE id=%s AND (
            %s='orion_admin'
            OR (%s IN ('admin_empresa', 'parceiro_admin') AND id=%s)
            OR (%s='parceiro_admin' AND tipo='cliente' AND parceiro_id=%s)
        )
        """,
        (empresa_id, nivel, nivel, empresa_login_id, nivel, empresa_login_id),
    )
    if cursor.fetchone() is None:
        raise PermissionError("Você não tem permissão para configurar esta empresa.")


def _gravar_notificacao(cursor, empresa_id, whatsapp, modo, temperaturas, *,
                        responsavel_leads=None, email_notificacao=None):
    whatsapp = (whatsapp or "").strip()
    if whatsapp:
        telefone = re.sub(r"\D", "", whatsapp.removesuffix("@c.us"))
        numero_valido = re.fullmatch(r"[+0-9(). -]+(?:@c\.us)?", whatsapp) and re.fullmatch(r"[1-9][0-9]{7,14}", telefone)
        if not numero_valido and not re.fullmatch(r"[1-9][0-9]{0,29}@lid", whatsapp):
            raise ValueError("Informe um WhatsApp válido, com DDI e DDD.")
    if modo not in {"desativado", "todas", "temperaturas"}:
        raise ValueError("Selecione um modo de notificação válido.")
    temperaturas = sorted(set(temperaturas)) if modo == "temperaturas" else []
    if modo == "temperaturas" and (not temperaturas or not set(temperaturas) <= {"fria", "morna", "quente"}):
        raise ValueError("Selecione pelo menos uma temperatura válida.")
    if modo != "desativado" and not whatsapp:
        cursor.execute("""
            SELECT notificacao_destino_personalizado OR NULLIF(btrim(whatsapp_notificacao), '') IS NOT NULL
              FROM empresa_atendimento_config WHERE empresa_id=%s FOR UPDATE
        """, (empresa_id,))
        config_atual = cursor.fetchone()
        if empresa_id != 1 or (config_atual and config_atual[0]):
            raise ValueError("Informe o WhatsApp de notificação antes de ativar os alertas.")
    cursor.execute(
        """
        INSERT INTO empresa_atendimento_config (
            empresa_id, whatsapp_notificacao, notificacao_leads_modo, notificacao_leads_temperaturas,
            notificacao_leads_ativada_em, notificacao_destino_personalizado,
            responsavel_leads, email_notificacao
        ) VALUES (%s,%s,%s,%s::json,CASE WHEN %s <> 'desativado' THEN now() END,%s::text IS NOT NULL,%s,%s)
        ON CONFLICT (empresa_id) DO UPDATE SET
            responsavel_leads = COALESCE(EXCLUDED.responsavel_leads, empresa_atendimento_config.responsavel_leads),
            email_notificacao = COALESCE(EXCLUDED.email_notificacao, empresa_atendimento_config.email_notificacao),
            notificacao_destino_personalizado =
                empresa_atendimento_config.notificacao_destino_personalizado OR
                NULLIF(btrim(empresa_atendimento_config.whatsapp_notificacao), '') IS DISTINCT FROM EXCLUDED.whatsapp_notificacao,
            whatsapp_notificacao = EXCLUDED.whatsapp_notificacao,
            notificacao_leads_modo = EXCLUDED.notificacao_leads_modo,
            notificacao_leads_temperaturas = EXCLUDED.notificacao_leads_temperaturas,
            notificacao_leads_ativada_em = CASE WHEN EXCLUDED.notificacao_leads_modo <> 'desativado'
                THEN COALESCE(empresa_atendimento_config.notificacao_leads_ativada_em, EXCLUDED.notificacao_leads_ativada_em)
            END,
            atualizado_em = CURRENT_TIMESTAMP
        """,
        (empresa_id, whatsapp or None, modo, json.dumps(temperaturas), modo, whatsapp or None,
         responsavel_leads, email_notificacao),
    )


def salvar_notificacoes_empresa(empresa_id, nivel, empresa_login_id, *, whatsapp_notificacao, modo, temperaturas,
                                responsavel_leads=None, email_notificacao=None):
    conn = conectar()
    try:
        with conn, conn.cursor() as cursor:
            _exigir_admin(cursor, empresa_id, nivel, empresa_login_id)
            _gravar_notificacao(
                cursor, empresa_id, whatsapp_notificacao, modo, temperaturas,
                responsavel_leads=responsavel_leads, email_notificacao=email_notificacao,
            )
    finally:
        conn.close()
