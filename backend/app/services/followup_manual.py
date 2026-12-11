"""Ingresso seletivo no motor compartilhado de Follow-up."""

from datetime import datetime, timezone
from uuid import uuid4

from app.models.models import Cliente, ConexaoCanal, Conversa, Especialista, FollowupAgendamento, FollowupConfiguracao, Lead, Mensagem
from app.services.followup_destinatario_service import chat_id_whatsapp_valido
from app.services.followup_horarios import (
    calcular_primeiro_followup,
    horario_followup_permitido,
)
from app.services.followup_service import contato_descadastrado, verificar_elegibilidade_primeiro_followup


def verificar_agendamento(db, agendamento):
    if agendamento.modalidade != "manual":
        return verificar_elegibilidade_primeiro_followup(
            db, empresa_id=agendamento.empresa_id, lead_id=agendamento.lead_id,
        )
    return verificar_manual(db, agendamento)


def responsavel_comercial_manual(db, lead):
    if lead is None:
        return None

    if lead.especialista_id is not None:
        return lead.especialista_id

    if lead.conversa_id is None:
        return None

    original = db.query(Conversa).filter_by(
        id=lead.conversa_id,
        empresa_id=lead.empresa_id,
    ).first()

    return original.especialista_id if original is not None else None


def vinculo_comercial_manual_valido(db, lead, conversa):
    if lead is None or conversa is None:
        return False

    if lead.empresa_id != conversa.empresa_id:
        return False

    original = None

    if lead.conversa_id is not None:
        original = db.query(Conversa).filter_by(
            id=lead.conversa_id,
            empresa_id=lead.empresa_id,
        ).first()

        if original is None:
            return False

    cliente_id = lead.cliente_id

    if original is not None:
        if (
            cliente_id is not None
            and original.cliente_id is not None
            and cliente_id != original.cliente_id
        ):
            return False

        cliente_id = cliente_id or original.cliente_id

    if lead.conversa_id == conversa.id:
        return True

    responsavel = responsavel_comercial_manual(db, lead)

    return (
        cliente_id is not None
        and conversa.cliente_id == cliente_id
        and responsavel is not None
        and conversa.especialista_id == responsavel
    )


def verificar_manual(db, agendamento):
    empresa_id = agendamento.empresa_id
    lead = db.query(Lead).filter_by(id=agendamento.lead_id, empresa_id=empresa_id).first()
    conversa = db.query(Conversa).filter_by(id=agendamento.conversa_id, empresa_id=empresa_id).first()
    if not vinculo_comercial_manual_valido(db, lead, conversa):
        return False, "conversa_divergente"
    if not agendamento.operador_manual_id or contato_descadastrado(db, conversa):
        return False, "contato_sem_permissao"
    if conversa.canal != "whatsapp" or not chat_id_whatsapp_valido(conversa.identificador):
        return False, "destinatario_invalido"
    if conversa.conexao_canal_id is None or conversa.conexao_canal_id != agendamento.conexao_manual_id:
        return False, "conexao_divergente"
    conexao = db.query(ConexaoCanal).filter_by(
        id=agendamento.conexao_manual_id, empresa_id=empresa_id,
        ativo=True, operacao_suspensa=False, provedor="waha", canal="whatsapp",
        sofia_institucional=False, pareamento_waha_pendente=False,
    ).first()
    responsavel = responsavel_comercial_manual(db, lead)

    if (
        conexao is None
        or not conexao.sessao_waha
        or not responsavel
        or conexao.especialista_id != responsavel
    ):
        return False, "conexao_do_responsavel_indisponivel"
    vinculo = Conversa.id == conversa.id

    if lead.conversa_id is not None:
        vinculo = vinculo | (Conversa.id == lead.conversa_id)

    cliente_id = lead.cliente_id or conversa.cliente_id

    if cliente_id is not None:
        vinculo = vinculo | (Conversa.cliente_id == cliente_id)

    conversas_cliente = db.query(Conversa.id).filter(
        Conversa.empresa_id == empresa_id,
        vinculo,
    )

    recebidas = db.query(Mensagem.id).filter(
        Mensagem.empresa_id == empresa_id,
        Mensagem.conversa_id.in_(conversas_cliente),
        Mensagem.from_me.is_(False),
        Mensagem.remetente == "cliente",
    )
    if recebidas.filter(Mensagem.criado_em > agendamento.entrada_lead_em.replace(tzinfo=None)).first():
        return False, "cliente_respondeu_apos_inicio_manual"
    return True, "elegivel_manual"


def vendedor_responsavel(db, *, empresa_id, usuario_id, especialista_id):
    if not usuario_id or not especialista_id:
        return False

    return db.query(Especialista.id).filter_by(
        empresa_id=empresa_id,
        usuario_id=usuario_id,
        id=especialista_id,
    ).first() is not None


def listar_conexoes_comerciais_manual(
    db, *, empresa_id, especialista_id,
):
    if not especialista_id:
        return []

    return db.query(ConexaoCanal).filter_by(
        empresa_id=empresa_id,
        especialista_id=especialista_id,
        provedor="waha",
        canal="whatsapp",
        ativo=True,
        operacao_suspensa=False,
        sofia_institucional=False,
        pareamento_waha_pendente=False,
    ).filter(
        ConexaoCanal.sessao_waha.is_not(None),
        ConexaoCanal.sessao_waha != "",
    ).order_by(ConexaoCanal.id).all()


def selecionar_conexao_comercial_manual(
    db, *, empresa_id, especialista_id, conversa_original=None,
    conexao_id=None,
):
    if not especialista_id:
        return None, "cliente_sem_responsavel"

    conexoes = listar_conexoes_comerciais_manual(
        db,
        empresa_id=empresa_id,
        especialista_id=especialista_id,
    )

    if conexao_id is not None:
        for conexao in conexoes:
            if conexao.id == conexao_id:
                return conexao, "conexao_comercial_validada"

        return None, "conexao_comercial_nao_autorizada"

    if not conexoes:
        return None, "conexao_do_responsavel_indisponivel"

    if conversa_original is not None:
        for conexao in conexoes:
            if conexao.id == conversa_original.conexao_canal_id:
                return conexao, "conexao_comercial_validada"

    if len(conexoes) != 1:
        return None, "selecionar_conexao_comercial"

    return conexoes[0], "conexao_comercial_validada"


def preparar_conversa_comercial_manual(
    db, *, lead, original, conexao, somente_consulta=False,
):
    from app.services.central_whatsapp_contatos import identificar_telefone_waha

    empresa_id = lead.empresa_id

    if original is not None:
        if contato_descadastrado(db, original):
            return None, "contato_sem_permissao"

        if (
            original.conexao_canal_id == conexao.id
            and original.canal == "whatsapp"
            and chat_id_whatsapp_valido(original.identificador)
        ):
            return original, "conversa_comercial_validada"

    cliente_id = lead.cliente_id or (
        original.cliente_id if original is not None else None
    )

    cliente = db.query(Cliente).filter_by(
        id=cliente_id, empresa_id=empresa_id,
    ).first() if cliente_id else None

    if cliente is None:
        return None, "cliente_sem_cadastro_vinculado"

    telefone = "".join(
        c for c in (cliente.telefone or "")
        if c.isascii() and c.isdigit()
    )

    if not 10 <= len(telefone) <= 15:
        return None, "destinatario_invalido"

    existentes = db.query(Conversa).filter(
        Conversa.empresa_id == empresa_id,
        Conversa.conexao_canal_id == conexao.id,
        Conversa.canal == "whatsapp",
        (Conversa.cliente_id == cliente.id)
        | (Conversa.telefone == telefone)
        | (Conversa.identificador == f"{telefone}@c.us"),
    ).limit(2).all()

    if existentes:
        if len(existentes) != 1:
            return None, "conversa_comercial_duplicada"

        conversa = existentes[0]

        if not vinculo_comercial_manual_valido(db, lead, conversa):
            return None, "conversa_divergente"

        if contato_descadastrado(db, conversa):
            return None, "contato_sem_permissao"

        return conversa, "conversa_comercial_validada"

    bloqueado = db.query(Conversa.id).filter(
        Conversa.empresa_id == empresa_id,
        Conversa.canal == "whatsapp",
        Conversa.followup_descadastrado_em.isnot(None),
        (Conversa.cliente_id == cliente.id)
        | (Conversa.telefone == telefone)
        | (Conversa.identificador == f"{telefone}@c.us"),
    ).first()

    if bloqueado:
        return None, "contato_sem_permissao"

    if somente_consulta:
        return None, "elegivel_manual"

    try:
        identificador = identificar_telefone_waha(
            conexao.sessao_waha, telefone,
        )
    except ValueError:
        return None, "telefone_nao_confirmado"

    existente = db.query(Conversa).filter_by(
        empresa_id=empresa_id,
        conexao_canal_id=conexao.id,
        canal="whatsapp",
        identificador=identificador,
    ).first()

    if existente is not None:
        if not vinculo_comercial_manual_valido(db, lead, existente):
            return None, "conversa_divergente"

        if contato_descadastrado(db, existente):
            return None, "contato_sem_permissao"

        return existente, "conversa_comercial_validada"

    conversa = Conversa(
        empresa_id=empresa_id,
        cliente_id=cliente.id,
        conexao_canal_id=conexao.id,
        especialista_id=conexao.especialista_id,
        canal="whatsapp",
        identificador=identificador,
        telefone=telefone,
        nome=cliente.nome,
        etapa="inicio",
        status_atendimento="em_atendimento_humano",
        humano_assumiu=True,
        historico="",
    )

    db.add(conversa)
    db.flush()

    if contato_descadastrado(db, conversa):
        return None, "contato_sem_permissao"

    return conversa, "conversa_comercial_criada"


def sequencia_em_andamento(db, *, empresa_id, lead_id, conversa_id):
    vinculo = FollowupAgendamento.lead_id == lead_id

    if conversa_id is not None:
        vinculo = vinculo | (
            FollowupAgendamento.conversa_id == conversa_id
        )

    lead = db.query(Lead).filter_by(
        id=lead_id,
        empresa_id=empresa_id,
    ).first()

    cliente_id = lead.cliente_id if lead is not None else None

    if cliente_id is None and conversa_id is not None:
        conversa = db.query(Conversa).filter_by(
            id=conversa_id,
            empresa_id=empresa_id,
        ).first()

        if conversa is not None:
            cliente_id = conversa.cliente_id

    if cliente_id is not None:
        leads_cliente = db.query(Lead.id).filter(
            Lead.empresa_id == empresa_id,
            Lead.cliente_id == cliente_id,
        )

        conversas_cliente = db.query(Conversa.id).filter(
            Conversa.empresa_id == empresa_id,
            Conversa.cliente_id == cliente_id,
        )

        vinculo = (
            vinculo
            | FollowupAgendamento.lead_id.in_(leads_cliente)
            | FollowupAgendamento.conversa_id.in_(conversas_cliente)
        )

    return db.query(FollowupAgendamento.id).filter(
        FollowupAgendamento.empresa_id == empresa_id,
        vinculo,
        FollowupAgendamento.status.in_(
            ("pendente", "processando", "pausado", "inconclusivo")
        ),
    ).first() is not None


def _agendar_data(config, base, minutos):
    return calcular_primeiro_followup(
        base, intervalo_minutos=minutos, fuso_horario=config.fuso_horario,
        segunda_sexta_inicio=config.segunda_sexta_inicio, segunda_sexta_fim=config.segunda_sexta_fim,
        sabado_ativo=config.sabado_ativo, sabado_inicio=config.sabado_inicio, sabado_fim=config.sabado_fim,
        domingo_ativo=config.domingo_ativo,
    )


def validar_primeiro_envio_manual(config, data, agora=None):
    if data.tzinfo is None or data.utcoffset() is None:
        return False, "data_sem_fuso_horario"

    agora = agora or datetime.now(timezone.utc)

    if data <= agora:
        return False, "data_deve_ser_futura"

    permitido = horario_followup_permitido(
        data,
        fuso_horario=config.fuso_horario,
        segunda_sexta_inicio=config.segunda_sexta_inicio,
        segunda_sexta_fim=config.segunda_sexta_fim,
        sabado_ativo=config.sabado_ativo,
        sabado_inicio=config.sabado_inicio,
        sabado_fim=config.sabado_fim,
        domingo_ativo=config.domingo_ativo,
    )

    if not permitido:
        return False, "horario_fora_do_periodo_permitido"

    return True, "horario_permitido"


def criar_agendamento_manual(
    db,
    *,
    empresa_id,
    lead_id,
    operador_id,
    plano,
    somente_consulta=False,
    primeiro_envio_em=None,
    restringir_carteira=False,
    conexao_id=None,
):
    config = db.query(FollowupConfiguracao).filter_by(empresa_id=empresa_id, ativo=True).first()
    if config is None:
        return None, "followup_empresa_desativado"
    vinculo = db.query(Lead.conversa_id).filter_by(
        id=lead_id, empresa_id=empresa_id,
    ).first()

    if vinculo is None:
        return None, "lead_sem_conversa_valida"

    original = None

    if vinculo.conversa_id is not None:
        consulta = db.query(Conversa).filter_by(
            id=vinculo.conversa_id, empresa_id=empresa_id,
        )
        original = (
            consulta if somente_consulta
            else consulta.with_for_update()
        ).one_or_none()

        if original is None:
            return None, "conversa_divergente"

    consulta_lead = db.query(Lead).filter_by(
        id=lead_id,
        empresa_id=empresa_id,
        conversa_id=vinculo.conversa_id,
    )

    lead = (
        consulta_lead if somente_consulta
        else consulta_lead.with_for_update()
    ).first()

    if lead is None:
        return None, "conversa_divergente"

    responsavel = responsavel_comercial_manual(db, lead)

    if restringir_carteira and not vendedor_responsavel(
        db,
        empresa_id=empresa_id,
        usuario_id=operador_id,
        especialista_id=responsavel,
    ):
        return None, "cliente_fora_da_carteira"

    if not somente_consulta:
        cliente_id = lead.cliente_id or (
            original.cliente_id if original is not None else None
        )

        if cliente_id is not None:
            cliente_bloqueado = db.query(Cliente).filter_by(
                id=cliente_id,
                empresa_id=empresa_id,
            ).with_for_update().one_or_none()

            if cliente_bloqueado is None:
                return None, "cliente_sem_cadastro_vinculado"

    if sequencia_em_andamento(
        db, empresa_id=empresa_id, lead_id=lead_id,
        conversa_id=lead.conversa_id,
    ):
        return None, "sequencia_ativa_ou_inconclusiva"

    conexao, motivo = selecionar_conexao_comercial_manual(
        db,
        empresa_id=empresa_id,
        especialista_id=responsavel,
        conversa_original=original,
        conexao_id=conexao_id,
    )

    if conexao is None:
        return None, motivo

    if not somente_consulta:
        conexao = db.query(ConexaoCanal).filter_by(
            id=conexao.id,
            empresa_id=empresa_id,
            especialista_id=responsavel,
            ativo=True,
            operacao_suspensa=False,
            sofia_institucional=False,
            pareamento_waha_pendente=False,
            provedor="waha",
            canal="whatsapp",
        ).with_for_update().one_or_none()

        if conexao is None or not conexao.sessao_waha:
            return None, "conexao_do_responsavel_indisponivel"

    conversa, motivo = preparar_conversa_comercial_manual(
        db,
        lead=lead,
        original=original,
        conexao=conexao,
        somente_consulta=somente_consulta,
    )

    if conversa is None:
        return None, motivo

    if sequencia_em_andamento(
        db, empresa_id=empresa_id,
        lead_id=lead_id, conversa_id=conversa.id,
    ):
        return None, "sequencia_ativa_ou_inconclusiva"

    agora = datetime.now(timezone.utc)
    agendamento = FollowupAgendamento(
        empresa_id=empresa_id, lead_id=lead_id, conversa_id=conversa.id, modalidade="manual",
        sequencia_id=uuid4().hex, plano_manual=plano, operador_manual_id=operador_id,
        conexao_manual_id=conversa.conexao_canal_id, numero_tentativa=1, entrada_lead_em=agora,
        status="pendente",
    )
    elegivel, motivo = verificar_manual(db, agendamento)
    if not elegivel:
        return None, motivo
    if somente_consulta:
        return None, motivo
    if primeiro_envio_em is not None:
        permitido, motivo = validar_primeiro_envio_manual(
            config, primeiro_envio_em
        )

        if not permitido:
            return None, motivo

        agendamento.agendado_para = (
            primeiro_envio_em.astimezone(timezone.utc)
        )
    else:
        agendamento.agendado_para = _agendar_data(
            config, agora, plano[0]["intervalo_minutos"]
        )
    db.add(agendamento)
    db.flush()
    return agendamento, "agendado"


def etapa_manual(agendamento):
    plano = agendamento.plano_manual or []
    numero = agendamento.numero_tentativa
    return plano[numero - 1] if 1 <= numero <= len(plano) else None


def criar_proxima_manual(db, anterior, enviado_em):
    plano = anterior.plano_manual or []
    numero = anterior.numero_tentativa + 1
    if numero > len(plano):
        return None, "limite_tentativas_atingido"
    elegivel, motivo = verificar_manual(db, anterior)
    if not elegivel:
        return None, motivo
    config = db.query(FollowupConfiguracao).filter_by(empresa_id=anterior.empresa_id, ativo=True).first()
    if config is None:
        return None, "followup_empresa_desativado"
    novo = FollowupAgendamento(
        empresa_id=anterior.empresa_id, lead_id=anterior.lead_id, conversa_id=anterior.conversa_id,
        modalidade="manual", sequencia_id=anterior.sequencia_id, plano_manual=plano,
        operador_manual_id=anterior.operador_manual_id, conexao_manual_id=anterior.conexao_manual_id,
        numero_tentativa=numero, entrada_lead_em=anterior.entrada_lead_em, status="pendente",
        agendado_para=_agendar_data(config, enviado_em, plano[numero - 1]["intervalo_minutos"]),
    )
    db.add(novo)
    db.flush()
    return novo, "proximo_agendamento_criado"
