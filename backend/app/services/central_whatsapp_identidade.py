"""Identidade disponível em eventos autenticados de conversas comerciais."""

import re
from typing import NamedTuple

from sqlalchemy import or_

from app.models.models import Conversa
from app.services.followup_vinculo_conversa_waha import localizar_conversa_entrada_waha
from app.services.waha_identificadores import aliases_chat, chat_canonico, chat_no_id_mensagem, id_individual_waha


class IdentidadeContatoWaha(NamedTuple):
    nome: str | None
    nome_salvo: bool
    telefone: str | None
    chat_alternativo: str | None


def _nome(valor):
    if not isinstance(valor, str):
        return None
    valor = valor.strip()
    if (not valor or valor.casefold() == "contato whatsapp"
            or re.search(r"@(?:lid|c\.us|s\.whatsapp\.net|g\.us)$", valor, re.IGNORECASE)
            or re.fullmatch(r"[+\d\s().-]+", valor)):
        return None
    return valor[:150]


def _chave_chat(payload, mensagem_id, *, saida):
    dados = payload.get("_data")
    if not isinstance(dados, dict):
        dados = {}
    individual = id_individual_waha(mensagem_id)
    chat_do_id = chat_canonico(chat_no_id_mensagem(mensagem_id, saida))
    if payload.get("fromMe") is saida and individual and not chat_no_id_mensagem(mensagem_id, not saida):
        for chave in (dados.get("key"), payload.get("key")):
            if not isinstance(chave, dict) or chave.get("fromMe") is not saida or chave.get("id") != individual:
                continue
            remoto = chat_canonico(chave.get("remoteJid"))
            outro = chat_canonico(chave.get("remoteJidAlt"))
            if not isinstance(remoto, str) or not re.fullmatch(r"[0-9]+@(?:lid|c\.us)", remoto):
                continue
            if (not isinstance(outro, str) or not re.fullmatch(r"[0-9]+@(?:lid|c\.us)", outro)
                    or remoto.endswith("@lid") == outro.endswith("@lid")):
                outro = None
            if chat_do_id in (None, remoto, outro):
                return remoto, outro
    return None, None


def _info_gows(payload, mensagem_id, saida):
    dados = payload.get("_data")
    info = dados.get("Info") if isinstance(dados, dict) else None
    if not isinstance(info, dict) or info.get("IsGroup") is not False or info.get("IsFromMe") is not saida:
        return None
    individual = id_individual_waha(mensagem_id)
    chat = chat_canonico(info.get("Chat"))
    chat_do_id = chat_canonico(chat_no_id_mensagem(mensagem_id, saida))
    if (payload.get("fromMe") is not saida or not individual or info.get("ID") != individual
            or not isinstance(chat, str) or not re.fullmatch(r"[0-9]+@(?:lid|c\.us)", chat)
            or chat != chat_do_id):
        return None
    outro = chat_canonico(info.get("RecipientAlt" if saida else "SenderAlt"))
    if (not isinstance(outro, str) or not re.fullmatch(r"[0-9]+@(?:lid|c\.us)", outro)
            or chat.endswith("@lid") == outro.endswith("@lid")):
        outro = None
    return chat, outro, info.get("PushName")


def destinatario_chave_waha(payload, mensagem_id, *, motor=None):
    if motor == "GOWS":
        info = _info_gows(payload, mensagem_id, True)
        return info[0] if info else None
    return _chave_chat(payload, mensagem_id, saida=True)[0]


def identidade_contato_waha(payload, chat, mensagem_id, *, saida=False, motor=None):
    chat = chat_canonico(chat)
    dados = payload.get("_data")
    if not isinstance(dados, dict):
        dados = {}
    if motor == "GOWS":
        remoto, outro, push_name = _info_gows(payload, mensagem_id, saida) or (None, None, None)
        if chat not in (remoto, outro):
            push_name = None
    else:
        remoto, outro = _chave_chat(payload, mensagem_id, saida=saida)
        push_name = None
    alternativo = outro if remoto == chat else remoto if outro == chat else None
    telefone = next((pn[1] for item in (chat, alternativo) if isinstance(item, str)
                     and (pn := re.fullmatch(r"([1-9][0-9]{7,14})@c\.us", item))), None)

    chats = tuple(filter(None, (chat, alternativo)))
    contatos = (payload.get("contact"), dados.get("contact"))
    contatos += (payload.get("recipient"),) if saida else (payload.get("sender"),)
    for contato in contatos:
        if (isinstance(contato, dict) and contato.get("isMyContact") is True
                and contato.get("isMe") is not True
                and chat_canonico(contato.get("id")) in chats):
            salvo = _nome(contato.get("name"))
            if salvo:
                return IdentidadeContatoWaha(salvo, True, telefone, alternativo)
    if saida:
        return IdentidadeContatoWaha(None, False, telefone, alternativo)
    perfil = next((nome for valor in (push_name, payload.get("pushName"), dados.get("pushName"),
                                      payload.get("pushname"), dados.get("pushname"), dados.get("notifyName"))
                   if (nome := _nome(valor))), None)
    return IdentidadeContatoWaha(perfil, False, telefone, alternativo)


def localizar_conversa_comercial_waha(db, conexao, chat, identidade, *, permitir_legada=True):
    if permitir_legada and not identidade.chat_alternativo and not identidade.telefone:
        return localizar_conversa_entrada_waha(
            db, empresa_id=conexao.empresa_id, conexao_id=conexao.id, chat_id=chat,
        )
    escopo = db.query(Conversa).filter_by(
        empresa_id=conexao.empresa_id, conexao_canal_id=conexao.id, canal="whatsapp",
    )
    diretas = escopo.filter(Conversa.identificador.in_(aliases_chat(chat))).order_by(
        (Conversa.identificador == chat).desc(), Conversa.id.desc(),
    ).limit(2).all()
    if diretas:
        if not permitir_legada and len(diretas) > 1:
            raise ValueError("identidade_waha_ambigua")
        return diretas[0]
    criterios = []
    if identidade.chat_alternativo:
        criterios.append(Conversa.identificador.in_(aliases_chat(identidade.chat_alternativo)))
    if identidade.telefone:
        criterios.append(Conversa.telefone == identidade.telefone)
    if criterios:
        candidatas = escopo.filter(or_(*criterios)).limit(2).all()
        if len(candidatas) > 1:
            raise ValueError("identidade_waha_ambigua")
        if candidatas:
            return candidatas[0]
    if not permitir_legada:
        return None
    return localizar_conversa_entrada_waha(
        db, empresa_id=conexao.empresa_id, conexao_id=conexao.id, chat_id=chat,
    )


def enriquecer_conversa_waha(conversa, identidade):
    if identidade.nome and (identidade.nome_salvo or not _nome(conversa.nome)):
        conversa.nome = identidade.nome
    if identidade.telefone and not (conversa.telefone and re.fullmatch(r"\+?[1-9][0-9]{7,14}", conversa.telefone)):
        conversa.telefone = identidade.telefone
