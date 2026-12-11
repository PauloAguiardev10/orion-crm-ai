"""Processamento seguro de follow-ups pendentes, sem envio."""

from datetime import datetime, timezone

from app.models.models import (
    Conversa,
    FollowupAgendamento,
    FollowupConfiguracao,
    FollowupModeloMensagem,
)
from app.services.followup_manual import etapa_manual, verificar_agendamento


def processar_agendamento_pendente(
    db,
    *,
    agendamento_id: int,
    empresa_id: int,
    agora: datetime | None = None,
) -> tuple[str, str]:
    """
    Avalia um agendamento sem enviar mensagens.

    A transacao e controlada pelo chamador.
    """

    if agora is None:
        agora = datetime.now(timezone.utc)

    if agora.tzinfo is None or agora.utcoffset() is None:
        raise ValueError("A data atual precisa ter fuso horario.")

    agendamento = (
        db.query(FollowupAgendamento)
        .filter(
            FollowupAgendamento.id == agendamento_id,
            FollowupAgendamento.empresa_id == empresa_id,
        )
        .with_for_update()
        .first()
    )

    if agendamento is None:
        return "ignorado", "agendamento_nao_encontrado"

    if agendamento.status != "pendente":
        return "ignorado", "agendamento_nao_pendente"

    if agendamento.agendado_para > agora:
        return "ignorado", "agendamento_ainda_nao_venceu"

    elegivel, motivo = verificar_agendamento(db, agendamento)

    if not elegivel:
        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        return "cancelado", motivo

    return "elegivel", "aguardando_etapa_de_envio"


def processar_resposta_cliente_followup(db, *, mensagem, criado_em_origem=None) -> None:
    """Aplica a resposta ao follow-up dentro da transação da mensagem."""
    from app.models.models import Lead
    from app.services.followup_service import consultar_primeira_resposta_confirmada

    if mensagem.from_me is not False or mensagem.remetente != "cliente":
        return

    texto = (mensagem.texto or "").strip().casefold().rstrip(".!")
    if texto in {"stop", "sair", "descadastrar", "quero me descadastrar", "não quero receber mensagens"}:
        conversa = db.query(Conversa).filter_by(
            id=mensagem.conversa_id, empresa_id=mensagem.empresa_id,
        ).with_for_update().first()
        if conversa is not None:
            conversa.followup_descadastrado_em = datetime.now(timezone.utc)
        cancelar_followups_pendentes_por_resposta(
            db,
            empresa_id=mensagem.empresa_id,
            conversa_id=mensagem.conversa_id,
            modalidade="manual",
        )
        cancelar_followups_pendentes_por_resposta(db, empresa_id=mensagem.empresa_id, conversa_id=mensagem.conversa_id)
    else:
        cancelar_followups_pendentes_por_resposta(
            db, empresa_id=mensagem.empresa_id, conversa_id=mensagem.conversa_id,
            modalidade="manual", resposta_em=criado_em_origem or mensagem.criado_em,
        )

    primeira = consultar_primeira_resposta_confirmada(
        db, empresa_id=mensagem.empresa_id, conversa_id=mensagem.conversa_id,
    )
    if (
        primeira is None
        or primeira.criado_em is None
        or mensagem.criado_em is None
        or (mensagem.criado_em, mensagem.id) <= (primeira.criado_em, primeira.id)
    ):
        return

    cancelar_followups_pendentes_por_resposta(
        db, empresa_id=mensagem.empresa_id, conversa_id=mensagem.conversa_id,
    )
    (
        db.query(Lead)
        .filter(
            Lead.empresa_id == mensagem.empresa_id,
            Lead.conversa_id == mensagem.conversa_id,
            Lead.status == "Aguardando resposta",
        )
        .update({Lead.status: "Em qualificação"}, synchronize_session=False)
    )


def cancelar_followups_pendentes_por_resposta(
    db,
    *,
    empresa_id: int,
    conversa_id: int,
    agora: datetime | None = None,
    modalidade: str | None = None,
    resposta_em: datetime | None = None,
) -> int:
    """
    Cancela follow-ups pendentes quando o cliente responde.

    Nao altera Lead, Conversa ou Mensagem.
    Nao executa commit nem envia mensagens.
    """

    if empresa_id <= 0 or conversa_id <= 0:
        raise ValueError("Empresa e conversa devem possuir IDs validos.")

    if agora is None:
        agora = datetime.now(timezone.utc)

    if agora.tzinfo is None or agora.utcoffset() is None:
        raise ValueError("A data precisa conter fuso horario.")

    # Mantem a mesma ordem de bloqueios da autorizacao:
    # primeiro Conversa, depois FollowupAgendamento.
    conversa = (
        db.query(Conversa)
        .filter(
            Conversa.id == conversa_id,
            Conversa.empresa_id == empresa_id,
        )
        .with_for_update()
        .first()
    )

    if conversa is None:
        return 0

    from app.models.models import Lead

    vinculo = FollowupAgendamento.conversa_id == conversa_id

    if modalidade == "manual":
        cliente_id = conversa.cliente_id

        if cliente_id is not None:
            conversas_cliente = db.query(Conversa.id).filter(
                Conversa.empresa_id == empresa_id,
                Conversa.cliente_id == cliente_id,
            )

            leads_cliente = db.query(Lead.id).filter(
                Lead.empresa_id == empresa_id,
                (
                    (Lead.cliente_id == cliente_id)
                    | Lead.conversa_id.in_(conversas_cliente)
                ),
            )

            vinculo = (
                vinculo
                | FollowupAgendamento.conversa_id.in_(conversas_cliente)
                | FollowupAgendamento.lead_id.in_(leads_cliente)
            )

    consulta = db.query(FollowupAgendamento).filter(
        FollowupAgendamento.empresa_id == empresa_id,
        vinculo,
        FollowupAgendamento.status.in_(
            ("pendente", "processando", "pausado")
        ),
    )

    if modalidade is not None:
        consulta = consulta.filter(
            FollowupAgendamento.modalidade == modalidade
        )

    agendamentos = (
        consulta.order_by(FollowupAgendamento.id)
        .with_for_update()
        .all()
    )

    cancelados = 0

    for agendamento in agendamentos:
        if modalidade and agendamento.modalidade != modalidade:
            continue
        if resposta_em is not None:
            data_resposta = resposta_em if resposta_em.tzinfo else resposta_em.replace(tzinfo=timezone.utc)
            if data_resposta <= agendamento.entrada_lead_em:
                continue
        if (
            agendamento.status == "processando"
            and agendamento.envio_iniciado_em is not None
        ):
            continue

        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        cancelados += 1

    return cancelados


def reservar_agendamento_pendente(
    db,
    *,
    empresa_id: int,
    agora: datetime | None = None,
    duracao_reserva_segundos: int = 120,
) -> tuple[int | None, str]:
    """
    Reserva um agendamento vencido de uma empresa.

    Ordem dos bloqueios: Conversa -> FollowupAgendamento.
    Nao envia mensagens e nao executa commit.
    """
    from datetime import timedelta
    from uuid import uuid4

    if empresa_id <= 0:
        raise ValueError("Empresa deve possuir ID valido.")

    if duracao_reserva_segundos <= 0:
        raise ValueError("Duracao da reserva deve ser positiva.")

    if agora is None:
        agora = datetime.now(timezone.utc)

    if agora.tzinfo is None or agora.utcoffset() is None:
        raise ValueError("A data precisa conter fuso horario.")

    candidatos = (
        db.query(
            FollowupAgendamento.id,
            FollowupAgendamento.conversa_id,
        )
        .filter(
            FollowupAgendamento.empresa_id == empresa_id,
            FollowupAgendamento.status == "pendente",
            FollowupAgendamento.agendado_para <= agora,
        )
        .order_by(
            FollowupAgendamento.agendado_para.asc(),
            FollowupAgendamento.id.asc(),
        )
        .all()
    )

    for candidato in candidatos:
        if candidato.conversa_id is None:
            continue

        conversa = (
            db.query(Conversa)
            .filter(
                Conversa.id == candidato.conversa_id,
                Conversa.empresa_id == empresa_id,
            )
            .with_for_update(skip_locked=True)
            .first()
        )

        if conversa is None:
            continue

        agendamento = (
            db.query(FollowupAgendamento)
            .filter(
                FollowupAgendamento.id == candidato.id,
                FollowupAgendamento.empresa_id == empresa_id,
                FollowupAgendamento.conversa_id == conversa.id,
                FollowupAgendamento.status == "pendente",
                FollowupAgendamento.agendado_para <= agora,
            )
            .with_for_update(skip_locked=True)
            .first()
        )

        if agendamento is None:
            continue

        elegivel, motivo = verificar_agendamento(db, agendamento)

        if not elegivel:
            agendamento.status = "cancelado"
            agendamento.cancelado_em = agora
            agendamento.atualizado_em = agora
            db.flush()
            db.info["followup_cancelamento_atual"] = (
                empresa_id, agendamento.id
            )
            return None, motivo

        agendamento.status = "processando"
        agendamento.envio_iniciado_em = None
        agendamento.reservado_em = agora
        agendamento.reserva_token = str(uuid4())
        agendamento.reserva_expira_em = (
            agora + timedelta(seconds=duracao_reserva_segundos)
        )
        agendamento.atualizado_em = agora

        db.flush()
        return agendamento.id, "reservado"

    return None, "nenhum_agendamento_pendente"


def finalizar_agendamento_reservado(
    db,
    *,
    empresa_id: int,
    agendamento_id: int,
    reserva_token: str,
    status_envio: str,
    mensagem_id_externo: str | None = None,
    agora: datetime | None = None,
) -> tuple[bool, str]:
    """
    Finaliza uma reserva pertencente a empresa e ao token informado.

    Nao envia mensagens e nao executa commit.
    """
    if empresa_id <= 0 or agendamento_id <= 0:
        raise ValueError("IDs devem ser positivos.")

    if not reserva_token or not reserva_token.strip():
        raise ValueError("Token de reserva obrigatorio.")

    resultados = {
        "aceito_waha": "enviado",
        "falha_envio": "falha",
        "timeout_envio_inconclusivo": "inconclusivo",
    }

    if status_envio not in resultados:
        raise ValueError("Resultado de envio desconhecido.")

    if agora is None:
        agora = datetime.now(timezone.utc)

    if agora.tzinfo is None or agora.utcoffset() is None:
        raise ValueError("Data precisa conter fuso horario.")

    referencia = (
        db.query(FollowupAgendamento.conversa_id)
        .filter(
            FollowupAgendamento.id == agendamento_id,
            FollowupAgendamento.empresa_id == empresa_id,
        )
        .first()
    )

    if referencia is None or referencia.conversa_id is None:
        return False, "conversa_nao_identificada"

    conversa = (
        db.query(Conversa)
        .filter(
            Conversa.id == referencia.conversa_id,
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
            FollowupAgendamento.status == "processando",
            FollowupAgendamento.reserva_token == reserva_token,
        )
        .with_for_update()
        .first()
    )

    if agendamento is None:
        return False, "reserva_nao_encontrada_ou_invalidada"

    if agendamento.envio_iniciado_em is None:
        return False, "envio_nao_autorizado"

    novo_status = resultados[status_envio]

    agendamento.status = novo_status
    agendamento.atualizado_em = agora
    agendamento.tentativas_envio = (
        (agendamento.tentativas_envio or 0) + 1
    )

    if novo_status == "enviado":
        agendamento.enviado_em = agora
        agendamento.erro_envio = None
        agendamento.mensagem_id_externo = mensagem_id_externo

    elif novo_status == "falha":
        agendamento.erro_envio = "falha_envio"

    else:
        agendamento.erro_envio = "timeout_envio_inconclusivo"

    db.flush()

    if novo_status == "enviado":
        from app.services.followup_agendamento_service import (
            criar_proximo_agendamento,
        )

        try:
            with db.begin_nested():
                criar_proximo_agendamento(
                    db,
                    agendamento_anterior=agendamento,
                    enviado_em=agora,
                )
        except Exception as erro:
            import logging

            logging.getLogger(__name__).exception(
                "Falha ao criar proxima tentativa de follow-up "
                "(empresa_id=%s, agendamento_id=%s): %s",
                empresa_id,
                agendamento_id,
                erro,
            )

    return True, novo_status



def confirmar_inicio_envio_followup(
    db,
    *,
    empresa_id: int,
    agendamento_id: int,
    reserva_token: str,
    agora: datetime | None = None,
) -> tuple[bool, str]:
    """Confirma o inicio da tentativa, sem commit nem envio HTTP."""
    if agora is None:
        agora = datetime.now(timezone.utc)

    referencia = (
        db.query(FollowupAgendamento.conversa_id)
        .filter(
            FollowupAgendamento.id == agendamento_id,
            FollowupAgendamento.empresa_id == empresa_id,
        )
        .first()
    )

    if referencia is None or referencia.conversa_id is None:
        return False, "agendamento_nao_encontrado"

    conversa = (
        db.query(Conversa)
        .filter(
            Conversa.id == referencia.conversa_id,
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
            FollowupAgendamento.status == "processando",
            FollowupAgendamento.reserva_token == reserva_token,
        )
        .with_for_update()
        .first()
    )

    if agendamento is None:
        return False, "reserva_invalidada"

    if agendamento.envio_iniciado_em is not None:
        return False, "envio_ja_iniciado"

    if (
        agendamento.reserva_expira_em is None
        or agendamento.reserva_expira_em <= agora
    ):
        return False, "reserva_expirada"

    elegivel, motivo = verificar_agendamento(db, agendamento)
    if elegivel and agendamento.modalidade == "manual":
        config = db.query(FollowupConfiguracao).filter_by(empresa_id=empresa_id, ativo=True).first()
        if config is None:
            elegivel, motivo = False, "followup_empresa_desativado"

    if not elegivel:
        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        db.flush()
        return False, motivo

    agendamento.envio_iniciado_em = agora
    agendamento.atualizado_em = agora
    db.flush()

    return True, "inicio_envio_confirmado"


def recuperar_reservas_expiradas(
    db,
    *,
    empresa_id: int,
    agora: datetime | None = None,
    limite: int = 100,
) -> int:
    """
    Marca reservas expiradas como inconclusivas.

    Nao reenvia mensagens e nao executa commit.
    O chamador deve confirmar a transacao.
    """
    if empresa_id <= 0:
        raise ValueError("Empresa deve possuir ID valido.")

    if limite <= 0:
        raise ValueError("Limite deve ser positivo.")

    if agora is None:
        agora = datetime.now(timezone.utc)

    if agora.tzinfo is None or agora.utcoffset() is None:
        raise ValueError("Data precisa conter fuso horario.")

    agendamentos = (
        db.query(FollowupAgendamento)
        .filter(
            FollowupAgendamento.empresa_id == empresa_id,
            FollowupAgendamento.status == "processando",
            FollowupAgendamento.reserva_expira_em.isnot(None),
            FollowupAgendamento.reserva_expira_em <= agora,
        )
        .order_by(
            FollowupAgendamento.reserva_expira_em.asc(),
            FollowupAgendamento.id.asc(),
        )
        .with_for_update(skip_locked=True)
        .limit(limite)
        .all()
    )

    for agendamento in agendamentos:
        if agendamento.envio_iniciado_em is None:
            agendamento.status = "pendente"
            agendamento.erro_envio = None
            agendamento.reservado_em = None
            agendamento.reserva_token = None
            agendamento.reserva_expira_em = None
        else:
            agendamento.status = "inconclusivo"
            agendamento.erro_envio = (
                "reserva_expirada_resultado_envio_desconhecido"
            )
        agendamento.atualizado_em = agora

    if agendamentos:
        db.flush()

    return len(agendamentos)


def autorizar_envio_followup_reservado(
    db,
    *,
    empresa_id: int,
    agendamento_id: int,
    reserva_token: str,
    agora: datetime | None = None,
) -> tuple[bool, str]:
    """
    Autoriza o envio de uma reserva valida.

    O chamador deve executar COMMIT antes de chamar o WAHA.
    Nao envia mensagens e nao executa COMMIT.
    """
    if empresa_id <= 0 or agendamento_id <= 0:
        raise ValueError("IDs devem ser positivos.")

    if not reserva_token or not reserva_token.strip():
        raise ValueError("Token de reserva obrigatorio.")

    if agora is None:
        agora = datetime.now(timezone.utc)

    if agora.tzinfo is None or agora.utcoffset() is None:
        raise ValueError("Data precisa conter fuso horario.")

    referencia = (
        db.query(
            FollowupAgendamento.conversa_id,
        )
        .filter(
            FollowupAgendamento.id == agendamento_id,
            FollowupAgendamento.empresa_id == empresa_id,
        )
        .first()
    )

    if referencia is None:
        return False, "agendamento_nao_encontrado"

    conversa_id = referencia.conversa_id

    if conversa_id is None:
        return False, "agendamento_sem_conversa"

    conversa = (
        db.query(Conversa)
        .filter(
            Conversa.id == conversa_id,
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
            FollowupAgendamento.conversa_id == conversa_id,
        )
        .with_for_update()
        .first()
    )

    if agendamento is None:
        return False, "reserva_invalidada"

    if agendamento.status != "processando":
        return False, "reserva_nao_processando"

    if agendamento.reserva_token != reserva_token:
        return False, "token_invalido"

    if agendamento.envio_iniciado_em is not None:
        return False, "envio_ja_autorizado"

    if (
        agendamento.reserva_expira_em is None
        or agendamento.reserva_expira_em <= agora
    ):
        return False, "reserva_expirada"

    elegivel, motivo = verificar_agendamento(db, agendamento)

    if not elegivel:
        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        db.flush()
        db.info["followup_cancelamento_atual"] = (
            empresa_id, agendamento.id
        )
        return False, motivo

    configuracao = (
        db.query(FollowupConfiguracao)
        .filter(FollowupConfiguracao.empresa_id == empresa_id)
        .first()
    )

    if configuracao is None or not configuracao.ativo:
        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        db.flush()
        db.info["followup_cancelamento_atual"] = (
            empresa_id, agendamento.id
        )
        return False, "followup_empresa_desativado"

    manual = agendamento.modalidade == "manual"
    if not manual and agendamento.numero_tentativa > configuracao.quantidade_tentativas:
        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        db.flush()
        db.info["followup_cancelamento_atual"] = (
            empresa_id, agendamento.id
        )
        return False, "limite_tentativas_atingido"

    modelo = etapa_manual(agendamento) if manual else (
        db.query(FollowupModeloMensagem)
        .filter(
            FollowupModeloMensagem.empresa_id == empresa_id,
            FollowupModeloMensagem.numero_tentativa == agendamento.numero_tentativa,
            FollowupModeloMensagem.ativo.is_(True),
        )
        .first()
    )

    if modelo is None:
        agendamento.status = "cancelado"
        agendamento.cancelado_em = agora
        agendamento.atualizado_em = agora
        db.flush()
        db.info["followup_cancelamento_atual"] = (
            empresa_id, agendamento.id
        )
        return False, "modelo_tentativa_desativado"


    from app.services.followup_horarios import (
        calcular_primeiro_followup,
        horario_followup_permitido,
    )

    parametros_horario = dict(
        fuso_horario=configuracao.fuso_horario,
        segunda_sexta_inicio=configuracao.segunda_sexta_inicio,
        segunda_sexta_fim=configuracao.segunda_sexta_fim,
        sabado_ativo=configuracao.sabado_ativo,
        sabado_inicio=configuracao.sabado_inicio,
        sabado_fim=configuracao.sabado_fim,
        domingo_ativo=configuracao.domingo_ativo,
    )

    if not horario_followup_permitido(
        agora,
        **parametros_horario,
    ):
        proximo_horario = calcular_primeiro_followup(
            agora,
            intervalo_minutos=1,
            **parametros_horario,
        )

        agendamento.agendado_para = proximo_horario
        agendamento.status = "pendente"
        agendamento.reserva_token = None
        agendamento.reservado_em = None
        agendamento.reserva_expira_em = None
        agendamento.atualizado_em = agora

        db.flush()
        db.info["followup_reagendamento_atual"] = (
            empresa_id,
            agendamento.id,
        )

        return False, "fora_horario_reagendado"

    # A autorizacao nao significa que o envio HTTP comecou.
    # O inicio sera confirmado em uma etapa transacional posterior.
    agendamento.atualizado_em = agora

    db.flush()

    return True, "envio_autorizado"
