from sqlalchemy.orm import Session

from app.models.models import Conversa, Mensagem
from app.services.central_whatsapp_ack import ACKS, PRIORIDADE, aplicar_ack_pendente, bloquear_correlacao_ack
from app.services.estados_mensagem import STATUS_PROCESSANDO, STATUS_ENVIO_CONFIRMADO_HTTP, STATUS_ENVIO_INCONCLUSIVO
from app.services.mensagem_service import registrar_resultado_envio
from app.services.waha_identificadores import aliases_chat, ids_waha_no_chat


def registrar_resultado_envio_central(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    mensagem_id: int,
    especialista_id: int,
    status_envio: str,
    mensagem_id_waha: str | None = None,
    sessao_waha: str | None = None,
) -> bool:
    """Registra o resultado de uma mensagem humana da Central."""

    conversa = db.query(Conversa).filter_by(id=conversa_id, empresa_id=empresa_id).with_for_update().first()
    if conversa is None:
        return False
    mensagem = (
        db.query(Mensagem)
        .filter(
            Mensagem.id == mensagem_id,
            Mensagem.empresa_id == empresa_id,
            Mensagem.conversa_id == conversa_id,
            Mensagem.especialista_id == especialista_id,
            Mensagem.remetente == "humano",
            Mensagem.from_me.is_(True),
            Mensagem.status_processamento == STATUS_PROCESSANDO,
            Mensagem.status_envio.is_(None),
        )
        .with_for_update()
        .first()
    )

    if mensagem is None:
        return False

    if (
        not sessao_waha
        or not mensagem.sessao_waha
        or mensagem.sessao_waha != sessao_waha
    ):
        return False

    correlacao = mensagem_id_waha or mensagem.mensagem_id_waha
    if correlacao and status_envio == STATUS_ENVIO_INCONCLUSIVO:
        bloquear_correlacao_ack(db, empresa_id, sessao_waha, correlacao)
    registrado = registrar_resultado_envio(
        db,
        empresa_id=empresa_id,
        conversa_id=conversa_id,
        mensagem_id=mensagem_id,
        status_envio=status_envio,
        mensagem_id_waha=mensagem_id_waha,
        sessao_waha=sessao_waha,
    )
    if registrado and correlacao and status_envio in (STATUS_ENVIO_CONFIRMADO_HTTP, STATUS_ENVIO_INCONCLUSIVO):
        if status_envio == STATUS_ENVIO_INCONCLUSIVO:
            aplicar_ack_pendente(db, empresa_id, sessao_waha, correlacao)
        ids = ids_waha_no_chat(correlacao, aliases_chat(conversa.identificador), saida=True)
        copias = db.query(Mensagem).filter(
            Mensagem.empresa_id == empresa_id, Mensagem.conversa_id == conversa_id,
            Mensagem.conexao_canal_id == conversa.conexao_canal_id, Mensagem.sessao_waha == sessao_waha,
            Mensagem.from_me.is_(True), Mensagem.remetente.in_(("historico", "aplicativo", "humano_whatsapp")),
            Mensagem.mensagem_id_externo.in_(ids) | Mensagem.mensagem_id_waha.in_(ids),
            Mensagem.central_eventos["duplicada_de"].as_string().is_(None),
        ).with_for_update().all()
        db.refresh(mensagem)
        prioridade = {estado: PRIORIDADE[ack] for ack, (_, estado, _) in ACKS.items() if ack != 3}
        for copia in copias:
            if prioridade.get(copia.status_envio, 0) > prioridade.get(mensagem.status_envio, 0):
                mensagem.status_envio = copia.status_envio
            copia.central_eventos = {**(copia.central_eventos or {}), "duplicada_de": mensagem.id}
    return registrado
