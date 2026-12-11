"""Consultas das configuracoes do Follow-up Automatico."""

from database.db import conectar


MODELOS_PADRAO_ORION = (
    (1, 180, "Olá! Tudo bem? Vi que ainda não conseguimos continuar nossa conversa. Gostaria de saber mais sobre como podemos ajudar?"),
    (2, 1440, "Olá! Passando para saber se ainda podemos ajudar você. Se tiver alguma dúvida, estamos à disposição."),
    (3, 2880, "Olá! Este é nosso último contato por enquanto. Se precisar de ajuda futuramente, será um prazer conversar com você."),
)


def listar_leads_followup_manual(empresa_id, *, nivel, empresa_login_id, usuario_id=None):
    validar_acesso_operacional_followup(nivel=nivel, empresa_login_id=empresa_login_id, empresa_id=empresa_id)
    conn = conectar()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT l.id, coalesce(nullif(trim(cliente.nome), ''), c.nome) AS nome,
                       coalesce(nullif(trim(cliente.telefone), ''), c.telefone) AS telefone,
                       l.temperatura, l.score, coalesce(e.nome, nullif(l.responsavel, 'Não atribuído')) AS vendedor,
                       l.criado_em AS entrada,
                       l.origem, l.produto AS servico, l.status, c.followup_descadastrado_em,
                       contato.ultimo_contato, contato.ultima_entrada, contato.ultimo_envio
                FROM leads l
                LEFT JOIN conversas c ON c.empresa_id=l.empresa_id AND c.id=l.conversa_id
                LEFT JOIN clientes cliente ON cliente.empresa_id=l.empresa_id
                    AND cliente.id=coalesce(l.cliente_id,c.cliente_id)
                LEFT JOIN especialistas e ON e.empresa_id=l.empresa_id
                    AND e.id=coalesce(l.especialista_id,c.especialista_id)
                LEFT JOIN LATERAL (
                    SELECT max(m.criado_em) AS ultimo_contato,
                           max(m.criado_em) FILTER (WHERE m.from_me IS FALSE) AS ultima_entrada,
                           max(m.criado_em) FILTER (WHERE m.from_me IS TRUE) AS ultimo_envio
                    FROM mensagens m WHERE m.empresa_id=l.empresa_id AND m.conversa_id=c.id
                ) contato ON true
                WHERE l.empresa_id=%s
                  AND (%s IS FALSE OR e.usuario_id=%s)
                ORDER BY l.criado_em DESC, l.id DESC
            """, (int(empresa_id), nivel in {"usuario", "vendedor"}, usuario_id))
            colunas = [campo[0] for campo in cursor.description]
            return [dict(zip(colunas, linha)) for linha in cursor.fetchall()]
    finally:
        conn.close()


def listar_opcoes_followup_manual(empresa_id, *, nivel, empresa_login_id, usuario_id=None):
    validar_acesso_operacional_followup(nivel=nivel, empresa_login_id=empresa_login_id, empresa_id=empresa_id)
    if nivel in {"usuario", "vendedor"}:
        registros = listar_leads_followup_manual(
            empresa_id, nivel=nivel,
            empresa_login_id=empresa_login_id,
            usuario_id=usuario_id,
        )
        return {
            campo: {r[campo] for r in registros if r.get(campo)}
            for campo in ("vendedor", "servico", "origem")
        }
    conn = conectar()
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT 'vendedor', nome FROM especialistas WHERE empresa_id = %s
                UNION SELECT 'servico', nome FROM servicos WHERE empresa_id = %s
                UNION SELECT 'origem', origem FROM leads WHERE empresa_id = %s
            """, (empresa_id, empresa_id, empresa_id))
            opcoes = {"vendedor": set(), "servico": set(), "origem": set()}
            for campo, valor in cursor.fetchall():
                if valor and valor.strip():
                    opcoes[campo].add(valor)
            return opcoes
    finally:
        conn.close()


def restaurar_padrao_followup(empresa_id, *, nivel, empresa_login_id):
    validar_acesso_configuracoes_followup(nivel=nivel, empresa_login_id=empresa_login_id, empresa_id=empresa_id)
    conn = conectar()
    try:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE followup_configuracoes SET ativo=FALSE, modo='padrao_orion', quantidade_tentativas=3,
                        fuso_horario='America/Sao_Paulo', segunda_sexta_inicio='08:00', segunda_sexta_fim='18:00',
                        sabado_ativo=TRUE, sabado_inicio='08:00', sabado_fim='12:00',
                        domingo_ativo=FALSE, atualizado_em=now() WHERE empresa_id=%s
                """, (int(empresa_id),))
                if cursor.rowcount != 1:
                    raise ValueError("Crie a configuração da empresa antes de restaurá-la.")
                cursor.execute("DELETE FROM followup_modelos_mensagem WHERE empresa_id=%s", (int(empresa_id),))
                cursor.executemany("""
                    INSERT INTO followup_modelos_mensagem (empresa_id, numero_tentativa, intervalo_minutos, texto)
                    VALUES (%s, %s, %s, %s)
                """, [(int(empresa_id), *modelo) for modelo in MODELOS_PADRAO_ORION])
    finally:
        conn.close()


def inicializar_configuracoes_followup(empresa_id: int, *, nivel: str, empresa_login_id: int) -> None:
    """Cria a configuração recomendada, desativada, para uma empresa nova."""
    validar_acesso_configuracoes_followup(nivel=nivel, empresa_login_id=empresa_login_id, empresa_id=empresa_id)
    conn = conectar()
    try:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO followup_configuracoes
                        (empresa_id, ativo, modo, quantidade_tentativas, fuso_horario,
                         segunda_sexta_inicio, segunda_sexta_fim, sabado_ativo, sabado_inicio, sabado_fim, domingo_ativo)
                    VALUES (%s, FALSE, 'padrao_orion', 3, 'America/Sao_Paulo',
                            '08:00', '18:00', TRUE, '08:00', '12:00', FALSE)
                    ON CONFLICT (empresa_id) DO NOTHING
                    RETURNING empresa_id
                    """,
                    (int(empresa_id),),
                )
                if cursor.fetchone() is not None:
                    cursor.executemany(
                        """
                        INSERT INTO followup_modelos_mensagem (empresa_id, numero_tentativa, intervalo_minutos, texto)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (empresa_id, numero_tentativa) DO NOTHING
                        """,
                        [(int(empresa_id), *modelo) for modelo in MODELOS_PADRAO_ORION],
                    )
    finally:
        conn.close()


def carregar_configuracoes_followup(
    empresa_id: int,
    *,
    nivel: str,
    empresa_login_id: int,
) -> dict:
    """Consulta configuracoes e modelos da empresa autorizada."""

    validar_acesso_operacional_followup(
        nivel=nivel,
        empresa_login_id=empresa_login_id,
        empresa_id=empresa_id,
    )

    empresa_id = int(empresa_id)

    if empresa_id <= 0:
        raise ValueError("Empresa invalida.")

    conn = conectar()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    ativo,
                    modo,
                    quantidade_tentativas,
                    fuso_horario,
                    segunda_sexta_inicio,
                    segunda_sexta_fim,
                    sabado_ativo,
                    sabado_inicio,
                    sabado_fim,
                    domingo_ativo
                FROM followup_configuracoes
                WHERE empresa_id = %s
                """,
                (empresa_id,),
            )

            registro = cursor.fetchone()

            if registro is None:
                return {
                    "configuracao": None,
                    "mensagens": [],
                }

            colunas = [coluna[0] for coluna in cursor.description]
            configuracao = dict(zip(colunas, registro))

            cursor.execute(
                """
                SELECT
                    numero_tentativa,
                    intervalo_minutos,
                    texto,
                    ativo
                FROM followup_modelos_mensagem
                WHERE empresa_id = %s
                ORDER BY numero_tentativa
                """,
                (empresa_id,),
            )

            colunas = [coluna[0] for coluna in cursor.description]

            mensagens = [
                dict(zip(colunas, linha))
                for linha in cursor.fetchall()
            ]

            return {
                "configuracao": configuracao,
                "mensagens": mensagens,
            }

    finally:
        conn.close()


def salvar_configuracoes_followup(
    empresa_id: int,
    *,
    nivel: str,
    empresa_login_id: int,
    quantidade_tentativas: int,
    segunda_sexta_inicio,
    segunda_sexta_fim,
    sabado_ativo: bool,
    sabado_inicio,
    sabado_fim,
    domingo_ativo: bool,
    ativo: bool | None = None,
) -> None:
    """Salva a política da empresa. As flags globais do worker são independentes."""

    from datetime import time

    validar_acesso_configuracoes_followup(
        nivel=nivel,
        empresa_login_id=empresa_login_id,
        empresa_id=empresa_id,
    )

    empresa_id = int(empresa_id)
    quantidade_tentativas = int(quantidade_tentativas)

    if empresa_id <= 0:
        raise ValueError("Empresa invalida.")

    if not 1 <= quantidade_tentativas <= 10:
        raise ValueError("Quantidade de tentativas deve estar entre 1 e 10.")

    horarios = (
        segunda_sexta_inicio,
        segunda_sexta_fim,
        sabado_inicio,
        sabado_fim,
    )

    if not all(isinstance(valor, time) for valor in horarios):
        raise ValueError("Horarios invalidos.")

    if segunda_sexta_inicio >= segunda_sexta_fim:
        raise ValueError("Horario da semana invalido.")

    if sabado_inicio >= sabado_fim:
        raise ValueError("Horario de sabado invalido.")

    conn = conectar()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE followup_configuracoes
                SET
                    ativo = COALESCE(%s, ativo),
                    modo = 'personalizado',
                    quantidade_tentativas = %s,
                    segunda_sexta_inicio = %s,
                    segunda_sexta_fim = %s,
                    sabado_ativo = %s,
                    sabado_inicio = %s,
                    sabado_fim = %s,
                    domingo_ativo = %s,
                    atualizado_em = NOW()
                WHERE empresa_id = %s
                """,
                (
                    ativo,
                    quantidade_tentativas,
                    segunda_sexta_inicio,
                    segunda_sexta_fim,
                    sabado_ativo,
                    sabado_inicio,
                    sabado_fim,
                    domingo_ativo,
                    empresa_id,
                ),
            )

            if cursor.rowcount != 1:
                raise ValueError("Configuracao da empresa nao encontrada.")

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def validar_acesso_configuracoes_followup(
    *,
    nivel: str,
    empresa_login_id: int,
    empresa_id: int,
) -> None:
    """Valida o perfil e o contexto multiempresa autorizado."""

    from services.empresa_contexto_service import (
        listar_empresas_permitidas,
    )

    niveis_administrativos = {
        "orion_admin",
        "parceiro_admin",
        "admin_empresa",
    }

    if nivel not in niveis_administrativos:
        raise PermissionError(
            "Usuario sem permissao para configurar Follow-up."
        )

    empresa_login_id = int(empresa_login_id)
    empresa_id = int(empresa_id)

    if empresa_login_id <= 0 or empresa_id <= 0:
        raise PermissionError("Contexto de empresa invalido.")

    empresas = listar_empresas_permitidas(
        nivel,
        empresa_login_id,
    )

    ids_permitidos = set(
        empresas["id"].astype(int).tolist()
    )

    if empresa_id not in ids_permitidos:
        raise PermissionError(
            "Empresa nao autorizada para este usuario."
        )


def salvar_modelo_mensagem_followup(
    empresa_id: int,
    *,
    nivel: str,
    empresa_login_id: int,
    numero_tentativa: int,
    intervalo_minutos: int,
    texto: str,
    ativo: bool,
) -> None:
    """Cria ou atualiza o modelo na empresa autorizada."""

    validar_acesso_configuracoes_followup(
        nivel=nivel,
        empresa_login_id=empresa_login_id,
        empresa_id=empresa_id,
    )

    empresa_id = int(empresa_id)
    numero_tentativa = int(numero_tentativa)
    intervalo_minutos = int(intervalo_minutos)
    texto = str(texto).strip()

    if not 1 <= numero_tentativa <= 10:
        raise ValueError("Tentativa invalida.")

    if not 1 <= intervalo_minutos <= 43200:
        raise ValueError("Intervalo fora do limite permitido.")

    if not 1 <= len(texto) <= 4000:
        raise ValueError("Mensagem deve ter entre 1 e 4000 caracteres.")

    conn = conectar()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO followup_modelos_mensagem
                    (empresa_id, numero_tentativa, intervalo_minutos, texto, ativo)
                SELECT empresa_id, %s, %s, %s, %s
                FROM followup_configuracoes
                WHERE empresa_id = %s AND %s <= quantidade_tentativas
                ON CONFLICT (empresa_id, numero_tentativa) DO UPDATE SET
                    intervalo_minutos = EXCLUDED.intervalo_minutos,
                    texto = EXCLUDED.texto,
                    ativo = EXCLUDED.ativo,
                    atualizado_em = NOW()
                """,
                (
                    numero_tentativa,
                    intervalo_minutos,
                    texto,
                    bool(ativo),
                    empresa_id,
                    numero_tentativa,
                ),
            )

            if cursor.rowcount != 1:
                raise ValueError(
                    "Modelo nao encontrado para esta empresa."
                )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def listar_agendamentos_followup(
    empresa_id: int,
    *,
    nivel: str,
    empresa_login_id: int,
    usuario_id=None,
    limite: int = 200,
    somente_ativos: bool = False,
) -> list[dict]:
    """Lista agendamentos da empresa autorizada, sem alterar dados."""

    validar_acesso_operacional_followup(
        nivel=nivel,
        empresa_login_id=empresa_login_id,
        empresa_id=empresa_id,
    )

    empresa_id = int(empresa_id)
    limite = int(limite)

    if empresa_id <= 0:
        raise ValueError("Empresa invalida.")

    if not 1 <= limite <= 500:
        raise ValueError("Limite deve estar entre 1 e 500.")

    if somente_ativos:
        filtro_status = (
            "AND a.status IN "
            "('pendente', 'processando', 'pausado')"
        )
        ordenacao = "a.agendado_para ASC, a.id ASC"
        clausula_limite = ""
        parametros = (empresa_id,)
    else:
        filtro_status = ""
        ordenacao = "a.criado_em DESC, a.id DESC"
        clausula_limite = "LIMIT %s"
        parametros = (empresa_id, limite)

    filtro_carteira = ""
    if nivel in {"usuario", "vendedor"}:
        filtro_carteira = """
            AND a.modalidade = 'manual'
            AND especialista.usuario_id = %s
        """
        parametros = (
            (empresa_id, usuario_id)
            if somente_ativos
            else (empresa_id, usuario_id, limite)
        )

    conn = conectar()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT
                    a.id,
                    a.empresa_id,
                    a.lead_id,
                    a.conversa_id,
                    COALESCE(NULLIF(BTRIM(cliente.nome), ''), NULLIF(BTRIM(conversa.nome), '')) AS cliente_nome,
                    a.modalidade, lead.temperatura,
                    COALESCE(especialista.nome, NULLIF(lead.responsavel, 'Não atribuído')) AS vendedor,
                    recuperacao.resposta_em,
                    a.numero_tentativa,
                    a.agendado_para,
                    a.status,
                    a.tentativas_envio,
                    a.enviado_em,
                    a.cancelado_em,
                    a.cancelado_por_usuario_id,
                    a.motivo_cancelamento,
            a.reagendado_por_usuario_id,
            a.agendado_para_anterior,
            a.reagendado_em,
            a.quantidade_reagendamentos,
                    a.pausado_em,
                    a.pausado_por_usuario_id,
                    a.retomado_em,
                    a.retomado_por_usuario_id,
                    a.quantidade_pausas,
                    a.erro_envio,
                    a.criado_em
                FROM followup_agendamentos a
                LEFT JOIN conversas conversa ON conversa.id = a.conversa_id AND conversa.empresa_id = a.empresa_id
                LEFT JOIN leads lead ON lead.id = a.lead_id AND lead.empresa_id = a.empresa_id
                LEFT JOIN clientes cliente ON cliente.id = COALESCE(conversa.cliente_id, lead.cliente_id)
                    AND cliente.empresa_id = a.empresa_id
                LEFT JOIN especialistas especialista ON especialista.empresa_id=a.empresa_id
                    AND especialista.id=COALESCE(lead.especialista_id, conversa.especialista_id)
                LEFT JOIN LATERAL (
                    SELECT min(m.criado_em) AS resposta_em
                    FROM mensagens m
                    WHERE a.status='enviado' AND m.empresa_id=a.empresa_id AND m.conversa_id=a.conversa_id
                      AND m.from_me IS FALSE AND m.remetente='cliente'
                      AND (m.criado_em AT TIME ZONE 'UTC') > a.enviado_em
                      AND NOT EXISTS (
                          SELECT 1 FROM followup_agendamentos posterior
                          WHERE posterior.empresa_id=a.empresa_id AND posterior.conversa_id=a.conversa_id
                            AND posterior.status='enviado'
                            AND (posterior.enviado_em, posterior.id) > (a.enviado_em,a.id)
                            AND posterior.enviado_em <= (m.criado_em AT TIME ZONE 'UTC')
                      )
                ) recuperacao ON true
                WHERE a.empresa_id = %s
                {filtro_carteira}
                {filtro_status}
                ORDER BY {ordenacao}
                {clausula_limite}
                """,
                parametros,
            )

            colunas = [
                coluna[0]
                for coluna in cursor.description
            ]

            return [
                dict(zip(colunas, linha))
                for linha in cursor.fetchall()
            ]

    finally:
        conn.close()


def validar_acesso_operacional_followup(*, nivel, empresa_login_id, empresa_id):
    if nivel in {"usuario", "vendedor"}:
        if int(empresa_id or 0) <= 0:
            raise PermissionError("Empresa invalida.")
        if int(empresa_login_id or 0) != int(empresa_id):
            raise PermissionError("Empresa nao autorizada.")
        return

    validar_acesso_configuracoes_followup(
        nivel=nivel,
        empresa_login_id=empresa_login_id,
        empresa_id=empresa_id,
    )
