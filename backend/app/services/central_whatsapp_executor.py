from collections.abc import Callable

import json
import os
from urllib.parse import quote

import requests
from sqlalchemy.orm import Session

from app.models.models import Mensagem
from app.services.central_whatsapp_resultado import registrar_resultado_envio_central
from app.services.central_whatsapp_grupos import destinatario_central_valido
from app.services.estados_mensagem import (
    STATUS_PROCESSANDO,
    STATUS_ENVIO_CONFIRMADO_HTTP,
    STATUS_ENVIO_FALHA,
    STATUS_ENVIO_INCONCLUSIVO,
    STATUS_ENVIO_ENVIADA_WAHA,
    STATUS_ENVIO_ENTREGUE_WAHA,
    STATUS_ENVIO_LIDA_WAHA,
)


def obter_id_previo_central(sessao):
    from app.services.waha_destino import ConfiguracaoWahaInvalida, resolver_waha
    from app.services.waha_identificadores import id_individual_waha

    try:
        sessoes = json.loads(os.getenv("ORION_WAHA_IDS_PREVIOS_SESSOES", "[]"))
        if not isinstance(sessoes, list) or sessao not in sessoes:
            return None
        rota = resolver_waha(sessao)
        if not rota.chave_api:
            return None
        caminho = f"/api/{quote(rota.sessao, safe='')}/new-message-id"
        resposta = requests.get(rota.origem + caminho, headers=rota.headers, timeout=(3, 5),
                                allow_redirects=False)
        if resposta.status_code == 200:
            dados = resposta.json()
            ident = dados.get("id") if isinstance(dados, dict) else None
            if isinstance(ident, str) and len(ident) <= 180 and id_individual_waha(ident) == ident:
                return ident
    except (ConfiguracaoWahaInvalida, requests.RequestException, ValueError):
        return None
    return None


def executar_envio_central(
    db: Session,
    *,
    empresa_id: int,
    conversa_id: int,
    mensagem_id: int,
    especialista_id: int,
    sessao: str,
    chat_id: str,
    transportador: Callable,
) -> tuple[bool, str]:
    """Executa mensagem ja assumida, sem commit ou nova tentativa."""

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
            Mensagem.sessao_waha == sessao,
        )
        .first()
    )

    if mensagem is None:
        return False, "mensagem_indisponivel"

    if not sessao or not destinatario_central_valido(sessao, chat_id):
        return False, "destinatario_invalido"

    if not mensagem.midia_url and not (mensagem.texto or "").strip():
        return False, "texto_invalido"

    if not callable(transportador):
        return False, "transportador_invalido"

    try:
        sucesso, erro, id_waha = transportador(
            sessao,
            chat_id,
            mensagem.texto,
        )
    except Exception:
        sucesso, erro, id_waha = (
            False,
            STATUS_ENVIO_INCONCLUSIVO,
            None,
        )

    if sucesso is True and id_waha:
        estado = STATUS_ENVIO_CONFIRMADO_HTTP
    elif sucesso is True or erro == STATUS_ENVIO_INCONCLUSIVO:
        estado = STATUS_ENVIO_INCONCLUSIVO
    else:
        estado = STATUS_ENVIO_FALHA

    registrado = registrar_resultado_envio_central(
        db,
        empresa_id=empresa_id,
        conversa_id=conversa_id,
        mensagem_id=mensagem_id,
        especialista_id=especialista_id,
        status_envio=estado,
        mensagem_id_waha=id_waha if sucesso is True else None,
        sessao_waha=sessao,
    )

    if not registrado:
        return False, "resultado_nao_registrado"

    db.flush()
    db.refresh(mensagem)
    estado = mensagem.status_envio
    return estado in (
        STATUS_ENVIO_CONFIRMADO_HTTP, STATUS_ENVIO_ENVIADA_WAHA,
        STATUS_ENVIO_ENTREGUE_WAHA, STATUS_ENVIO_LIDA_WAHA,
    ), estado
