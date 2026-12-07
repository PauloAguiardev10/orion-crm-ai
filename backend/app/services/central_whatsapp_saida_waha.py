from sqlalchemy import func

from app.models.models import Cliente, ConexaoCanal, Conversa, Mensagem
from app.services.central_whatsapp_ack import ACKS, aplicar_ack_pendente, bloquear_correlacao_ack
from app.services.central_whatsapp_identidade import enriquecer_conversa_waha, localizar_conversa_comercial_waha
from app.services.followup_destinatario_service import chat_id_whatsapp_valido
from app.services.mensagem_service import registrar_mensagem
from app.services.central_whatsapp_midia import midia_ativa
from app.services.central_whatsapp_midia_entrada import anexar_midia_waha
from app.services.followup_service import REMETENTE_SAIDA_APLICATIVO
from app.services.waha_identificadores import aliases_chat, data_mensagem_waha, ids_waha_no_chat


def saida_central_ja_vinculada(db, conexao, destinatario, mensagem_id, identidade=None):
    chats = aliases_chat(destinatario)
    if identidade is not None and identidade.chat_alternativo:
        chats += aliases_chat(identidade.chat_alternativo)
    ids = ids_waha_no_chat(mensagem_id, chats, saida=True)
    if identidade is not None:
        conversa = localizar_conversa_comercial_waha(db, conexao, destinatario, identidade, permitir_legada=False)
    else:
        conversas = db.query(Conversa.id).filter_by(
            empresa_id=conexao.empresa_id, conexao_canal_id=conexao.id, canal="whatsapp",
        ).filter(Conversa.identificador.in_(chats)).order_by(Conversa.id).with_for_update().limit(2).all()
        conversa = conversas[0] if len(conversas) == 1 else None
    return conversa is not None and db.query(Mensagem.id).filter(
        Mensagem.empresa_id == conexao.empresa_id, Mensagem.sessao_waha == conexao.sessao_waha,
        Mensagem.conexao_canal_id == conexao.id, Mensagem.from_me.is_(True),
        Mensagem.remetente == "humano", Mensagem.mensagem_id_waha.in_(ids),
        Mensagem.conversa_id == conversa.id,
    ).first() is not None


def registrar_saida_aplicativo(
    db, *, conexao, destinatario, mensagem_id, payload, identidade=None,
):
    if not isinstance(mensagem_id, str) or not 0 < len(mensagem_id) <= 180:
        return "id_invalido"

    if not chat_id_whatsapp_valido(destinatario):
        return "destinatario_invalido"

    conexao = db.query(ConexaoCanal).filter_by(
        id=conexao.id,
        empresa_id=conexao.empresa_id,
        canal="whatsapp",
        provedor="waha",
        ativo=True,
    ).with_for_update().populate_existing().one_or_none()

    if conexao is None or conexao.operacao_suspensa:
        return "conexao_indisponivel"

    texto = payload.get("body")
    texto = texto.strip()[:4096] if isinstance(texto, str) else ""
    tem_midia = midia_ativa() and payload.get("hasMedia") is True
    if not texto and not tem_midia:
        return "saida_sem_texto"

    if identidade is not None:
        conversa = localizar_conversa_comercial_waha(db, conexao, destinatario, identidade, permitir_legada=False)
    else:
        conversas = db.query(Conversa).filter_by(
            empresa_id=conexao.empresa_id, conexao_canal_id=conexao.id, canal="whatsapp",
        ).filter(Conversa.identificador.in_(aliases_chat(destinatario))).with_for_update().limit(2).all()
        if len(conversas) > 1:
            return "conversa_ambigua"
        conversa = conversas[0] if conversas else None

    if conversa is None:
        conversa = Conversa(
            empresa_id=conexao.empresa_id,
            conexao_canal_id=conexao.id,
            especialista_id=conexao.especialista_id,
            canal="whatsapp",
            identificador=destinatario,
            etapa="inicio",
            status_atendimento="aguardando_humano",
            historico="",
        )
        db.add(conversa)
        db.flush()
    if identidade is not None:
        enriquecer_conversa_waha(conversa, identidade)
        if (conversa.cliente_id is None and identidade.telefone
                and conversa.telefone in (identidade.telefone, f"+{identidade.telefone}")):
            clientes = db.query(Cliente.id).filter(
                Cliente.empresa_id == conexao.empresa_id,
                Cliente.telefone.in_((identidade.telefone, f"+{identidade.telefone}")),
            ).limit(2).all()
            if len(clientes) == 1:
                conversa.cliente_id = clientes[0].id

    registro, criado = registrar_mensagem(
        db,
        empresa_id=conexao.empresa_id,
        conversa_id=conversa.id,
        cliente_id=conversa.cliente_id,
        remetente=REMETENTE_SAIDA_APLICATIVO,
        texto=texto,
        from_me=True,
        mensagem_id_externo=mensagem_id,
        criado_em=data_mensagem_waha(payload),
    )

    if registro.remetente != REMETENTE_SAIDA_APLICATIVO:
        return "id_mensagem_em_conflito"

    if not criado and (registro.texto or registro.midia_url) and not tem_midia:
        return "mensagem_duplicada"

    bloquear_correlacao_ack(db, conexao.empresa_id, conexao.sessao_waha, mensagem_id)
    registro.texto = texto or registro.texto
    registro.mensagem_id_waha = mensagem_id
    ack = payload.get("ack")
    confirmacao = ACKS.get(ack) if type(ack) is int else None
    if (confirmacao and payload.get("ackName") in (None, confirmacao[0])
            and (registro.status_envio is None or registro.status_envio in confirmacao[2])):
        registro.status_envio = confirmacao[1]
    registro.conexao_canal_id = conexao.id
    registro.especialista_id = conexao.especialista_id
    registro.sessao_waha = conexao.sessao_waha
    registro.status_processamento = "concluida"
    registro.processado_em = func.now()

    conversa.ultima_mensagem_humano_em = func.now()
    conversa.atualizado_em = func.now()
    db.flush()
    aplicar_ack_pendente(db, conexao.empresa_id, conexao.sessao_waha, mensagem_id)
    db.refresh(registro)

    if not tem_midia:
        from app.services.central_whatsapp_eventos_mensagem import aplicar_eventos_pendentes

        aplicar_eventos_pendentes(db, registro, mensagem_id)
    if tem_midia:
        if registro.midia_url is None:
            registro.tipo = "midia"
        return anexar_midia_waha(db, registro=registro, empresa_id=conexao.empresa_id,
                                 sessao=conexao.sessao_waha, mensagem_id=mensagem_id, payload=payload)
    db.flush()
    return "saida_aplicativo_registrada"
