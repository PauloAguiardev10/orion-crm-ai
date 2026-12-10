"""Gerenciamento de agendamentos de Follow-up."""

from datetime import datetime, timezone

from app.models.models import Conversa, FollowupAgendamento


def cancelar_agendamento_followup(
    db,
    *,
    empresa_id: int,
    agendamento_id: int,
    operador_id: int,
) -> tuple[bool, str]:
    """
    Cancela um agendamento antes do inicio do envio.

    Preserva o historico e respeita a ordem de bloqueios
    do motor de Follow-up.

    A transacao e controlada pelo chamador.
    """

    if empresa_id <= 0 or agendamento_id <= 0 or operador_id <= 0:
        raise ValueError("Identificadores invalidos.")

    candidato = (
        db.query(FollowupAgendamento.conversa_id)
        .filter(
            FollowupAgendamento.id == agendamento_id,
            FollowupAgendamento.empresa_id == empresa_id,
        )
        .first()
    )

    if candidato is None:
        return False, "agendamento_nao_encontrado"

    conversa = (
        db.query(Conversa)
        .filter(
            Conversa.id == candidato.conversa_id,
            Conversa.empresa_id == empresa_id,
        )
        .with_for_update()
        .first()
    )

    if conversa is None:
        return False, "conversa_nao_encontrada"

    agendamento = (
        db.query(FollowupAgendamento)
        .filter(
            FollowupAgendamento.id == agendamento_id,
            FollowupAgendamento.empresa_id == empresa_id,
            FollowupAgendamento.conversa_id == conversa.id,
        )
        .with_for_update()
        .populate_existing()
        .first()
    )

    if agendamento is None:
        return False, "agendamento_nao_encontrado"

    if agendamento.status == "cancelado":
        return True, "agendamento_ja_cancelado"

    if agendamento.status not in ("pendente", "processando", "pausado"):
        return False, "agendamento_nao_cancelavel"

    if (
        agendamento.status == "processando"
        and agendamento.envio_iniciado_em is not None
    ):
        return False, "envio_ja_iniciado"

    agora = datetime.now(timezone.utc)

    agendamento.status = "cancelado"
    agendamento.cancelado_em = agora
    agendamento.cancelado_por_usuario_id = operador_id
    agendamento.motivo_cancelamento = "cancelamento_manual"
    agendamento.atualizado_em = agora
    agendamento.reservado_em = None
    agendamento.reserva_token = None
    agendamento.reserva_expira_em = None

    db.flush()

    return True, "agendamento_cancelado"


def reagendar_followup(
    db,
    *,
    empresa_id: int,
    agendamento_id: int,
    nova_data: datetime,
    operador_id: int,
) -> tuple[bool, str]:
    from app.models.models import FollowupConfiguracao
    from app.services.followup_horarios import horario_followup_permitido
    from app.services.followup_manual import verificar_agendamento

    if empresa_id <= 0 or agendamento_id <= 0 or operador_id <= 0:
        raise ValueError("Identificadores invalidos.")

    if nova_data.tzinfo is None or nova_data.utcoffset() is None:
        return False, "data_sem_fuso_horario"

    nova_data = nova_data.astimezone(timezone.utc)

    candidato = db.query(FollowupAgendamento.conversa_id).filter(
        FollowupAgendamento.id == agendamento_id,
        FollowupAgendamento.empresa_id == empresa_id,
    ).first()

    if candidato is None:
        return False, "agendamento_nao_encontrado"

    conversa = db.query(Conversa).filter(
        Conversa.id == candidato.conversa_id,
        Conversa.empresa_id == empresa_id,
    ).with_for_update().first()

    if conversa is None:
        return False, "conversa_nao_encontrada"

    agendamento = db.query(FollowupAgendamento).filter(
        FollowupAgendamento.id == agendamento_id,
        FollowupAgendamento.empresa_id == empresa_id,
        FollowupAgendamento.conversa_id == conversa.id,
    ).with_for_update().populate_existing().first()

    if agendamento is None:
        return False, "agendamento_nao_encontrado"

    if agendamento.status != "pendente":
        return False, "agendamento_nao_editavel"

    agora = datetime.now(timezone.utc)

    if nova_data <= agora:
        return False, "data_deve_ser_futura"

    config = db.query(FollowupConfiguracao).filter_by(
        empresa_id=empresa_id,
        ativo=True,
    ).first()

    if config is None:
        return False, "followup_empresa_desativado"

    permitido = horario_followup_permitido(
        nova_data,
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

    elegivel, motivo = verificar_agendamento(db, agendamento)

    if not elegivel:
        return False, motivo

    if agendamento.agendado_para == nova_data:
        return True, "agendamento_sem_alteracao"

    agendamento.agendado_para_anterior = agendamento.agendado_para
    agendamento.reagendado_por_usuario_id = operador_id
    agendamento.reagendado_em = agora
    agendamento.quantidade_reagendamentos = (
        (agendamento.quantidade_reagendamentos or 0) + 1
    )
    agendamento.agendado_para = nova_data
    agendamento.atualizado_em = agora

    db.flush()

    return True, "agendamento_atualizado"


def _bloquear_agendamento_gestao(db, empresa_id, agendamento_id):
    candidato = db.query(FollowupAgendamento.conversa_id).filter(
        FollowupAgendamento.id == agendamento_id,
        FollowupAgendamento.empresa_id == empresa_id,
    ).first()

    if candidato is None:
        return None

    conversa = db.query(Conversa).filter(
        Conversa.id == candidato.conversa_id,
        Conversa.empresa_id == empresa_id,
    ).with_for_update().first()

    if conversa is None:
        return None

    return db.query(FollowupAgendamento).filter(
        FollowupAgendamento.id == agendamento_id,
        FollowupAgendamento.empresa_id == empresa_id,
        FollowupAgendamento.conversa_id == conversa.id,
    ).with_for_update().populate_existing().first()


def pausar_agendamento_followup(
    db, *, empresa_id, agendamento_id, operador_id
):
    if min(empresa_id, agendamento_id, operador_id) <= 0:
        raise ValueError("Identificadores invalidos.")

    agendamento = _bloquear_agendamento_gestao(
        db, empresa_id, agendamento_id
    )

    if agendamento is None:
        return False, "agendamento_nao_encontrado"

    if agendamento.status == "pausado":
        return True, "agendamento_ja_pausado"

    if agendamento.status not in ("pendente", "processando"):
        return False, "agendamento_nao_pausavel"

    if agendamento.envio_iniciado_em is not None:
        return False, "envio_ja_iniciado"

    agora = datetime.now(timezone.utc)

    agendamento.status = "pausado"
    agendamento.pausado_em = agora
    agendamento.pausado_por_usuario_id = operador_id
    agendamento.quantidade_pausas = (
        (agendamento.quantidade_pausas or 0) + 1
    )
    agendamento.atualizado_em = agora

    agendamento.reservado_em = None
    agendamento.reserva_token = None
    agendamento.reserva_expira_em = None

    db.flush()

    return True, "agendamento_pausado"


def retomar_agendamento_followup(
    db, *, empresa_id, agendamento_id,
    operador_id, nova_data=None
):
    from app.models.models import FollowupConfiguracao
    from app.services.followup_manual import (
        verificar_agendamento,
        validar_primeiro_envio_manual,
    )

    if min(empresa_id, agendamento_id, operador_id) <= 0:
        raise ValueError("Identificadores invalidos.")

    agendamento = _bloquear_agendamento_gestao(
        db, empresa_id, agendamento_id
    )

    if agendamento is None:
        return False, "agendamento_nao_encontrado"

    if agendamento.status != "pausado":
        return False, "agendamento_nao_pausado"

    config = db.query(FollowupConfiguracao).filter_by(
        empresa_id=empresa_id,
        ativo=True,
    ).first()

    if config is None:
        return False, "followup_empresa_desativado"

    elegivel, motivo = verificar_agendamento(
        db, agendamento
    )

    if not elegivel:
        return False, motivo

    agora = datetime.now(timezone.utc)

    data = (
        nova_data if nova_data is not None
        else agendamento.agendado_para
    )

    permitido, motivo = validar_primeiro_envio_manual(
        config, data, agora
    )

    if not permitido:
        if motivo == "data_deve_ser_futura":
            return False, "nova_programacao_necessaria"

        return False, motivo

    data = data.astimezone(timezone.utc)

    if data != agendamento.agendado_para:
        agendamento.agendado_para_anterior = (
            agendamento.agendado_para
        )
        agendamento.reagendado_em = agora
        agendamento.reagendado_por_usuario_id = operador_id
        agendamento.quantidade_reagendamentos = (
            (agendamento.quantidade_reagendamentos or 0) + 1
        )
        agendamento.agendado_para = data

    agendamento.status = "pendente"
    agendamento.retomado_em = agora
    agendamento.retomado_por_usuario_id = operador_id
    agendamento.atualizado_em = agora

    agendamento.reservado_em = None
    agendamento.reserva_token = None
    agendamento.reserva_expira_em = None
    agendamento.envio_iniciado_em = None

    db.flush()

    return True, "agendamento_retomado"
