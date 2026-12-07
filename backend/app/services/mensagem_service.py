
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import Conversa, Mensagem


def registrar_mensagem(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    remetente: str,
    texto: str,
    from_me: bool,
    cliente_id: int | None = None,
    mensagem_id_externo: str | None = None,
    conexao_canal_id: int | None = None,
    sessao_waha: str | None = None,
    central_resposta_waha: str | None = None,
    criado_em: datetime | None = None,
    anuncio_ctwa_id: str | None = None,
) -> tuple[Mensagem | None, bool]:
    """Registra uma mensagem sem efetuar commit da transacao."""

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
        raise ValueError(
            "Conversa nao encontrada para a empresa informada."
        )

    if conexao_canal_id is not None and conversa.conexao_canal_id != conexao_canal_id:
        raise ValueError("Conexao nao corresponde ao vinculo da conversa.")

    if cliente_id is not None:
        if conversa.cliente_id != cliente_id:
            raise ValueError(
                "Cliente nao corresponde ao vinculo da conversa."
            )

    if mensagem_id_externo:
        from app.services.waha_identificadores import aliases_chat, aliases_mensagem, ids_waha_no_chat

        ids = aliases_mensagem(mensagem_id_externo) if conversa.canal == "whatsapp" else (mensagem_id_externo,)
        consulta = db.query(Mensagem).filter(
                Mensagem.empresa_id == empresa_id,
                Mensagem.conversa_id == conversa_id,
        )
        if conversa.canal == "whatsapp" and from_me is False and conexao_canal_id is not None and sessao_waha:
            ids = ids_waha_no_chat(mensagem_id_externo, aliases_chat(conversa.identificador), saida=False)
            consulta = consulta.filter(
                Mensagem.from_me.is_(False),
                Mensagem.conexao_canal_id.is_(None) | (Mensagem.conexao_canal_id == conexao_canal_id),
                Mensagem.sessao_waha.is_(None) | (Mensagem.sessao_waha == sessao_waha),
            )
        existente = (
            consulta.filter(Mensagem.mensagem_id_externo.in_(ids))
            .order_by((Mensagem.mensagem_id_externo == mensagem_id_externo).desc())
            .first()
        )

        if existente is not None:
            return existente, False

    if (
        anuncio_ctwa_id and conversa.canal == "whatsapp"
        and from_me is False and remetente == "cliente"
        and not db.query(Mensagem.id).filter_by(
            empresa_id=empresa_id, conversa_id=conversa_id,
        ).first()
    ):
        conversa.anuncio_referral_id = anuncio_ctwa_id
        conversa.anuncio_referral_recebido_em = func.now()
        conversa.anuncio_referral_confirmado = True

    registro = Mensagem(
        empresa_id=empresa_id,
        conversa_id=conversa_id,
        cliente_id=cliente_id,
        remetente=remetente,
        texto=texto,
        from_me=from_me,
        mensagem_id_externo=mensagem_id_externo,
        status_processamento="recebida",
        conexao_canal_id=conexao_canal_id, sessao_waha=sessao_waha,
        central_resposta_waha=central_resposta_waha,
    )

    db.add(registro)
    if conversa.canal == "whatsapp":
        conversa.atualizado_em = func.now()
    db.flush()

    if conexao_canal_id is not None and sessao_waha and mensagem_id_externo:
        from app.services.central_whatsapp_eventos_mensagem import aplicar_eventos_pendentes

        aplicar_eventos_pendentes(db, registro, mensagem_id_externo)

    if from_me is False and remetente == "cliente":
        from app.services.followup_processamento_service import (
            processar_resposta_cliente_followup,
        )

        processar_resposta_cliente_followup(db, mensagem=registro, criado_em_origem=criado_em)

    if criado_em is not None:
        registro.criado_em = criado_em
    return registro, True


def persistir_mensagem_segura(
    *,
    empresa_id: int,
    conversa_id: int,
    remetente: str,
    texto: str,
    from_me: bool,
    cliente_id: int | None = None,
    mensagem_id_externo: str | None = None,
    retornar_id: bool = False,
    conexao_canal_id: int | None = None,
    sessao_waha: str | None = None,
    central_resposta_waha: str | None = None,
    criado_em: datetime | None = None,
    anuncio_ctwa_id: str | None = None,
) -> str | tuple[str, int | None]:
    """Retorna o resultado e, opcionalmente, o ID interno."""

    from app.database.database import SessionLocal

    db = None

    try:
        db = SessionLocal()
        registro, criado = registrar_mensagem(
            db,
            empresa_id=empresa_id,
            conversa_id=conversa_id,
            remetente=remetente,
            texto=texto,
            from_me=from_me,
            cliente_id=cliente_id,
            mensagem_id_externo=mensagem_id_externo,
            conexao_canal_id=conexao_canal_id, sessao_waha=sessao_waha,
            central_resposta_waha=central_resposta_waha,
            criado_em=criado_em,
            anuncio_ctwa_id=anuncio_ctwa_id,
        )

        db.commit()
        resultado = "criada" if criado else "duplicada"
        if retornar_id:
            return resultado, registro.id
        return resultado

    except Exception as erro:
        if db is not None:
            try:
                db.rollback()
            except Exception:
                pass

        from sqlalchemy.exc import IntegrityError

        causa = getattr(erro, "orig", None)
        sqlstate = (
            getattr(causa, "sqlstate", None)
            or getattr(causa, "pgcode", None)
        )

        diagnostico = getattr(causa, "diag", None)
        restricao = getattr(
            diagnostico, "constraint_name", None
        )

        if (
            isinstance(erro, IntegrityError)
            and sqlstate == "23505"
            and restricao == "ux_mensagens_empresa_conversa_externo"
            and mensagem_id_externo
        ):
            try:
                existente = (
                    db.query(Mensagem)
                    .filter(
                        Mensagem.empresa_id == empresa_id,
                        Mensagem.conversa_id == conversa_id,
                        Mensagem.mensagem_id_externo == mensagem_id_externo,
                    )
                    .first()
                )

                if existente is not None:
                    if retornar_id:
                        return "duplicada", existente.id
                    return "duplicada"

            except Exception as consulta_erro:
                db.rollback()
                print(
                    "[CRM MENSAGENS] falha ao consultar duplicada: "
                    f"{type(consulta_erro).__name__}: {consulta_erro}",
                    flush=True,
                )

        print(
            "[CRM MENSAGENS] falha ao persistir: "
            f"{type(erro).__name__}: {erro}",
            flush=True,
        )

        return ("erro", None) if retornar_id else "erro"

    finally:
        if db is not None:
            try:
                db.close()
            except Exception as erro:
                print(
                    "[CRM MENSAGENS] falha ao fechar sessao: "
                    f"{type(erro).__name__}: {erro}",
                    flush=True,
                )


def assumir_processamento_mensagem(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    mensagem_id: int,
) -> bool:
    """Reserva uma mensagem para processamento na transacao atual."""

    atualizados = (
        db.query(Mensagem)
        .filter(
            Mensagem.id == mensagem_id,
            Mensagem.empresa_id == empresa_id,
            Mensagem.conversa_id == conversa_id,
            Mensagem.status_processamento == "recebida",
        )
        .update(
            {
                Mensagem.status_processamento: "processando",
            },
            synchronize_session=False,
        )
    )

    return atualizados == 1


def concluir_processamento_mensagem(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    mensagem_id: int,
) -> bool:
    """Conclui uma mensagem reservada na transacao atual."""

    from sqlalchemy import func

    atualizados = (
        db.query(Mensagem)
        .filter(
            Mensagem.id == mensagem_id,
            Mensagem.empresa_id == empresa_id,
            Mensagem.conversa_id == conversa_id,
            Mensagem.status_processamento == "processando",
        )
        .update(
            {
                Mensagem.status_processamento: "concluida",
                Mensagem.processado_em: func.now(),
            },
            synchronize_session=False,
        )
    )

    return atualizados == 1


def registrar_resultado_envio(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    mensagem_id: int,
    status_envio: str,
    mensagem_id_waha: str | None = None,
    sessao_waha: str | None = None,
) -> bool:
    """Registra o resultado do envio sem efetuar commit."""

    from app.services.estados_mensagem import (
        STATUS_ENVIO_CONFIRMADO_HTTP,
        STATUS_ENVIO_FALHA,
        STATUS_ENVIO_INCONCLUSIVO,
        STATUS_ENVIO_NAO_APLICAVEL,
    )

    permitidos = {
        STATUS_ENVIO_CONFIRMADO_HTTP,
        STATUS_ENVIO_FALHA,
        STATUS_ENVIO_INCONCLUSIVO,
        STATUS_ENVIO_NAO_APLICAVEL,
    }

    if status_envio not in permitidos:
        raise ValueError("Status de envio invalido.")

    if mensagem_id_waha is not None:
        if not isinstance(mensagem_id_waha, str):
            raise ValueError("ID WAHA invalido.")
        mensagem_id_waha = mensagem_id_waha.strip()
        if not mensagem_id_waha or len(mensagem_id_waha) > 180:
            raise ValueError("ID WAHA invalido.")

    if sessao_waha is not None:
        if not isinstance(sessao_waha, str):
            raise ValueError("Sessao WAHA invalida.")
        sessao_waha = sessao_waha.strip()
        if not sessao_waha or len(sessao_waha) > 120:
            raise ValueError("Sessao WAHA invalida.")

    if mensagem_id_waha is not None:
        if (
            status_envio != STATUS_ENVIO_CONFIRMADO_HTTP
            or sessao_waha is None
        ):
            raise ValueError(
                "ID WAHA exige envio HTTP aceito e sessao valida."
            )

    valores_atualizacao = {
        Mensagem.status_envio: status_envio,
    }

    if mensagem_id_waha is not None:
        from app.services.central_whatsapp_ack import bloquear_correlacao_ack

        bloquear_correlacao_ack(db, empresa_id, sessao_waha, mensagem_id_waha)
        valores_atualizacao[Mensagem.mensagem_id_waha] = mensagem_id_waha
        valores_atualizacao[Mensagem.sessao_waha] = sessao_waha

    atualizados = (
        db.query(Mensagem)
        .filter(
            Mensagem.id == mensagem_id,
            Mensagem.empresa_id == empresa_id,
            Mensagem.conversa_id == conversa_id,
            Mensagem.status_envio.is_(None),
        )
        .update(
            valores_atualizacao,
            synchronize_session=False,
        )
    )

    if atualizados == 1 and status_envio == STATUS_ENVIO_CONFIRMADO_HTTP:
        from app.services.followup_service import registrar_entrada_followup

        registrar_entrada_followup(
            db,
            empresa_id=empresa_id,
            conversa_id=conversa_id,
            mensagem_id=mensagem_id,
        )
        if mensagem_id_waha is not None:
            from app.services.central_whatsapp_ack import aplicar_ack_pendente

            aplicar_ack_pendente(db, empresa_id, sessao_waha, mensagem_id_waha)
            from app.services.central_whatsapp_eventos_mensagem import aplicar_eventos_pendentes

            registro = db.query(Mensagem).filter_by(id=mensagem_id, empresa_id=empresa_id).populate_existing().one()
            aplicar_eventos_pendentes(db, registro, mensagem_id_waha)

    return atualizados == 1


def consultar_estado_mensagem(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    mensagem_id_externo: str,
) -> str | None:
    """Consulta o estado persistido de uma mensagem da conversa."""

    if not mensagem_id_externo or not mensagem_id_externo.strip():
        return None

    registro = (
        db.query(Mensagem)
        .filter(
            Mensagem.empresa_id == empresa_id,
            Mensagem.conversa_id == conversa_id,
            Mensagem.mensagem_id_externo == mensagem_id_externo,
        )
        .first()
    )

    if registro is None:
        return None

    return registro.status_processamento


def registrar_resposta_agente(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    texto: str,
    cliente_id: int | None = None,
    mensagem_id_externo: str | None = None,
) -> Mensagem:
    """Registra uma resposta da IA antes do envio pelo WAHA."""

    if not texto or not texto.strip():
        raise ValueError("Resposta do agente vazia.")

    registro, criado = registrar_mensagem(
        db,
        empresa_id=empresa_id,
        conversa_id=conversa_id,
        cliente_id=cliente_id,
        remetente="agente",
        texto=texto,
        from_me=True,
        mensagem_id_externo=mensagem_id_externo,
    )

    if not criado or registro is None:
        raise RuntimeError("Falha ao criar registro da resposta.")

    registro.status_processamento = "concluida"

    return registro

def listar_mensagens_pendentes(
    db: Session,
    empresa_id: int,
    limite: int = 100,
):
    """Consulta mensagens potencialmente interrompidas sem alterar o banco."""

    from sqlalchemy import func, text

    if empresa_id < 1:
        raise ValueError("Empresa invalida.")

    if not 1 <= limite <= 500:
        raise ValueError("Limite deve estar entre 1 e 500.")

    limite_tempo = func.now() - text("INTERVAL '5 minutes'")

    return (
        db.query(Mensagem)
        .filter(
            Mensagem.empresa_id == empresa_id,
            Mensagem.remetente == "cliente",
            Mensagem.status_processamento.in_(
                ["recebida", "processando", "falha"]
            ),
            Mensagem.criado_em < limite_tempo,
        )
        .order_by(Mensagem.criado_em.asc())
        .limit(limite)
        .all()
    )


def listar_respostas_sem_resultado_envio(
    db: Session,
    empresa_id: int,
    limite: int = 100,
):
    """Lista respostas sem resultado de envio, sem modificar registros."""

    from sqlalchemy import func, text

    if empresa_id < 1:
        raise ValueError("Empresa invalida.")

    if not 1 <= limite <= 500:
        raise ValueError("Limite deve estar entre 1 e 500.")

    limite_tempo = func.now() - text("INTERVAL '5 minutes'")

    return (
        db.query(Mensagem)
        .filter(
            Mensagem.empresa_id == empresa_id,
            Mensagem.remetente == "agente",
            Mensagem.from_me.is_(True),
            Mensagem.status_envio.is_(None),
            Mensagem.criado_em < limite_tempo,
        )
        .order_by(Mensagem.criado_em.asc())
        .limit(limite)
        .all()
    )
