"""Ingresso seletivo no motor compartilhado de Follow-up."""

from datetime import datetime, timezone
from uuid import uuid4

from app.models.models import ConexaoCanal, Conversa, FollowupAgendamento, FollowupConfiguracao, Lead, Mensagem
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


def verificar_manual(db, agendamento):
    empresa_id = agendamento.empresa_id
    lead = db.query(Lead).filter_by(id=agendamento.lead_id, empresa_id=empresa_id).first()
    conversa = db.query(Conversa).filter_by(id=agendamento.conversa_id, empresa_id=empresa_id).first()
    if lead is None or conversa is None or lead.conversa_id != conversa.id:
        return False, "conversa_divergente"
    if not agendamento.operador_manual_id or contato_descadastrado(db, conversa):
        return False, "contato_sem_permissao"
    if (
        conversa.humano_assumiu or conversa.etapa in {"aguardando_humano", "encaminhar", "finalizado"}
        or conversa.status_atendimento in {
            "aguardando_humano", "aguardando_atendimento_humano", "em_atendimento_humano", "finalizado",
        }
    ):
        return False, "atendimento_humano_assumiu"
    if conversa.canal != "whatsapp" or not chat_id_whatsapp_valido(conversa.identificador):
        return False, "destinatario_invalido"
    if conversa.conexao_canal_id is None or conversa.conexao_canal_id != agendamento.conexao_manual_id:
        return False, "conexao_divergente"
    conexao = db.query(ConexaoCanal).filter_by(
        id=agendamento.conexao_manual_id, empresa_id=empresa_id,
        ativo=True, operacao_suspensa=False, provedor="waha", canal="whatsapp",
    ).first()
    responsavel = lead.especialista_id or conversa.especialista_id
    if conexao is None or not responsavel or conexao.especialista_id != responsavel:
        return False, "conexao_do_responsavel_indisponivel"
    recebidas = db.query(Mensagem.id).filter_by(
        empresa_id=empresa_id, conversa_id=conversa.id, from_me=False, remetente="cliente",
    )
    if recebidas.first() is None:
        return False, "sem_relacionamento_registrado"
    if recebidas.filter(Mensagem.criado_em > agendamento.entrada_lead_em.replace(tzinfo=None)).first():
        return False, "cliente_respondeu_apos_inicio_manual"
    return True, "elegivel_manual"


def sequencia_em_andamento(db, *, empresa_id, lead_id, conversa_id):
    return db.query(FollowupAgendamento.id).filter(
        FollowupAgendamento.empresa_id == empresa_id,
        (FollowupAgendamento.lead_id == lead_id) | (FollowupAgendamento.conversa_id == conversa_id),
        FollowupAgendamento.status.in_(("pendente", "processando", "pausado", "inconclusivo")),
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
):
    config = db.query(FollowupConfiguracao).filter_by(empresa_id=empresa_id, ativo=True).first()
    if config is None:
        return None, "followup_empresa_desativado"
    vinculo = db.query(Lead.conversa_id).filter_by(id=lead_id, empresa_id=empresa_id).first()
    if not vinculo or not vinculo.conversa_id:
        return None, "lead_sem_conversa_valida"
    consulta = db.query(Conversa).filter_by(id=vinculo.conversa_id, empresa_id=empresa_id)
    conversa = (consulta if somente_consulta else consulta.with_for_update()).one_or_none()
    if conversa is None:
        return None, "conversa_divergente"
    consulta_lead = db.query(Lead).filter_by(id=lead_id, empresa_id=empresa_id, conversa_id=conversa.id)
    lead = (consulta_lead if somente_consulta else consulta_lead.with_for_update()).first()
    if lead is None:
        return None, "conversa_divergente"
    if sequencia_em_andamento(db, empresa_id=empresa_id, lead_id=lead_id, conversa_id=conversa.id):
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
