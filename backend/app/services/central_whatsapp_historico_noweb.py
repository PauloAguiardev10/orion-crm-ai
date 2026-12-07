"""Importa somente o historico explicitamente solicitado de uma conversa existente."""

import json
import logging
import os
from hashlib import sha256

from datetime import datetime, timezone
from urllib.parse import quote

import requests
from sqlalchemy import text

from app.models.models import Conversa, Mensagem
from app.services.central_whatsapp_citacoes import extrair_citacao_waha
from app.services.followup_destinatario_service import chat_id_whatsapp_valido
from app.services.central_whatsapp_grupos import nome_grupo
from app.services.waha_destino import PREFIXO, ConfiguracaoWahaInvalida, resolver_waha
from app.services.waha_gestao_transporte import extrair_numero_conta
from app.services.waha_identificadores import aliases_chat, chat_canonico, chat_no_id_mensagem, ids_waha_no_chat, jid_noweb
from app.services.central_whatsapp_ack import ACKS


logger = logging.getLogger(__name__)


class NumeroNowebDivergente(ValueError):
    pass


class ErroConsultaNoweb(ValueError):
    def __init__(self, codigo):
        super().__init__("historico_noweb_indisponivel")
        self.codigo = codigo


def chats_autorizados_noweb(sessao):
    try:
        valores = json.loads(os.getenv("ORION_WAHA_PAREAMENTO_CONTATOS", "{}"))[sessao]
    except (KeyError, ValueError, TypeError):
        return ()
    if not isinstance(valores, list):
        return ()
    return tuple(dict.fromkeys(chat_canonico(chat) for chat in valores if destinatario_noweb_valido(sessao, chat)))


def destinatario_noweb_valido(sessao, chat):
    return chat_id_whatsapp_valido(chat_canonico(chat)) or nome_grupo(sessao, chat) is not None


def catalogo_comercial_ativo(sessao):
    try:
        autorizadas = json.loads(os.getenv("ORION_WAHA_CATALOGO_COMERCIAL", "[]"))
    except ValueError:
        return False
    return isinstance(autorizadas, list) and sessao in autorizadas


def _consultar_noweb(cliente, rota, caminho, params=None, *, aceitar_ausente=False,
                    aceitar_contato_vazio=False, timeout=(3, 8)):
    try:
        resposta = cliente.get(rota.origem + caminho, headers=rota.headers, params=params,
                               timeout=timeout, allow_redirects=False)
    except requests.Timeout as erro:
        raise ErroConsultaNoweb("noweb_timeout") from erro
    except requests.RequestException as erro:
        raise ErroConsultaNoweb("noweb_conexao") from erro
    if aceitar_ausente and resposta.status_code == 404:
        return None
    if resposta.status_code != 200:
        raise ErroConsultaNoweb(f"noweb_http_{resposta.status_code}")
    if resposta.content == b"":
        if caminho == "/api/contacts" and aceitar_contato_vazio:
            logger.debug("noweb_resposta_vazia em /api/contacts")
            return None
        raise ErroConsultaNoweb("noweb_resposta_vazia")
    try:
        dados = resposta.json()
    except ValueError:
        raise ErroConsultaNoweb("noweb_json_invalido") from None
    if caminho == "/api/contacts" and not isinstance(dados, dict):
        raise ErroConsultaNoweb("noweb_dados_incompativeis")
    return dados


def _rota_noweb(http, sessao, numero_esperado=None):
    rota = resolver_waha(sessao)
    if not rota.chave_api:
        raise ErroConsultaNoweb("noweb_configuracao_invalida")
    fisica = quote(rota.sessao, safe="")
    estado = _consultar_noweb(http, rota, f"/api/sessions/{fisica}")
    config = estado.get("config") or {}
    engine = estado.get("engine")
    engine = engine.get("engine") if isinstance(engine, dict) else engine
    if (estado.get("name") != rota.sessao or estado.get("status") != "WORKING" or engine != "NOWEB"
            or config.get("noweb", {}).get("store", {}).get("enabled") is not True
            or sessao.startswith(PREFIXO) and (config.get("metadata") or {}).get("orionSessao") != sessao):
        raise ErroConsultaNoweb("noweb_sessao_indisponivel" if estado.get("status") != "WORKING"
                               else "noweb_dados_incompativeis")
    if numero_esperado is not None:
        eu = estado.get("me")
        if not extrair_numero_conta(eu):
            eu = _consultar_noweb(http, rota, f"/api/sessions/{fisica}/me")
        if extrair_numero_conta(eu) != numero_esperado.lstrip("+"):
            raise NumeroNowebDivergente("numero_noweb_divergente")
    return rota, fisica


def pagina_catalogo_noweb(sessao, deslocamento, numero_esperado=None):
    if not catalogo_comercial_ativo(sessao):
        return [], None
    with requests.Session() as http:
        rota, fisica = _rota_noweb(http, sessao, numero_esperado)
        pagina = _consultar_noweb(http, rota, f"/api/{fisica}/chats", {
            "limit": 100, "offset": deslocamento, "sortBy": "id", "sortOrder": "asc",
        })
    if not isinstance(pagina, list) or len(pagina) > 100:
        raise ValueError("catalogo_noweb_invalido")
    ids = [item.get("id") for item in pagina if isinstance(item, dict)]
    chats = list(dict.fromkeys(chat_canonico(chat) for chat in ids if destinatario_noweb_valido(sessao, chat)))
    return chats, assinatura_pagina(ids) if pagina else None


def assinatura_pagina(ids):
    return sha256(json.dumps(ids, sort_keys=True).encode()).hexdigest()


def obter_pagina_noweb(sessao_logica, identificador, *, deslocamento=0, ate=None,
                      pagina=False, desde=None, numero_esperado=None, aceitar_contato_vazio=False):
    from app.services.central_whatsapp_midia import midia_ativa

    agendar_anexos = pagina and midia_ativa()
    # Mantém a unidade dos offsets persistidos pela versão anterior.
    limite = 20 if agendar_anexos else 50
    try:
        grupo = nome_grupo(sessao_logica, identificador)
        chat = quote(jid_noweb(identificador), safe="")
        with requests.Session() as http:
            rota, sessao = _rota_noweb(http, sessao_logica, numero_esperado)
            historico = _consultar_noweb(http, rota, f"/api/{sessao}/chats/{chat}/messages", {
                "limit": limite, "offset": deslocamento, "downloadMedia": "false",
                **({"filter.timestamp.lte": ate} if ate is not None else {}),
                **({"filter.timestamp.gte": desde} if desde is not None else {}),
            })
            contato = None if grupo else _consultar_noweb(http, rota, "/api/contacts", {
                "session": rota.sessao, "contactId": chat_canonico(identificador),
            }, aceitar_ausente=numero_esperado is not None,
                aceitar_contato_vazio=aceitar_contato_vazio and numero_esperado is not None)
    except (NumeroNowebDivergente, ErroConsultaNoweb):
        raise
    except (requests.RequestException, ConfiguracaoWahaInvalida, ValueError, AttributeError, TypeError) as erro:
        raise ErroConsultaNoweb("noweb_dados_incompativeis") from erro
    if not isinstance(historico, list) or len(historico) > limite:
        raise ValueError("historico_noweb_invalido")
    return historico, contato, grupo, agendar_anexos, limite


def contato_confirma_chat(contato, identificador):
    aliases = aliases_chat(identificador)
    return isinstance(contato, dict) and not contato.get("isMe") and not contato.get("isGroup") and (
        contato.get("id") in aliases or (aliases[0].endswith("@lid") and contato.get("lid") in aliases)
    )


def aliases_contato(contato, identificador):
    aliases = aliases_chat(identificador)
    if not contato_confirma_chat(contato, identificador):
        return aliases
    lid = contato.get("lid")
    confirmados = (contato.get("id"), lid if isinstance(lid, str) and lid.endswith("@lid") else None)
    return tuple(dict.fromkeys((
        *aliases, *(alias for chat in confirmados if chat_id_whatsapp_valido(chat_canonico(chat))
                    for alias in aliases_chat(chat)),
    )))


def sincronizar_conversa_noweb(db, conexao, conversa_id, *, exigir_contato_confirmado=False,
                              deslocamento=0, ate=None, pagina=False, desde=None, captura=None, chat_waha=None,
                              recuperar_apos=None):
    if conexao.noweb_simplificado:
        raise ValueError("historico_noweb_desativado")

    def agendar_midia(registro, ident):
        from app.services.central_whatsapp_eventos_mensagem import aplicar_eventos_pendentes

        aplicar_eventos_pendentes(db, registro, ident)
        if registro.tipo == "excluida":
            return
        db.execute(text("""
            INSERT INTO central_sync_midias
                (mensagem_id, empresa_id, conexao_id, sessao, chat, id_waha)
            VALUES (:mensagem, :empresa, :conexao, :sessao, :chat, :id_waha)
            ON CONFLICT (mensagem_id) DO NOTHING
        """), {"mensagem": registro.id, "empresa": conexao.empresa_id, "conexao": conexao.id,
               "sessao": conexao.sessao_waha, "chat": identificador, "id_waha": ident})

    conversa = db.query(Conversa).filter_by(
        id=conversa_id, empresa_id=conexao.empresa_id, conexao_canal_id=conexao.id,
        canal="whatsapp",
    ).with_for_update().one_or_none()
    if conversa is None or not destinatario_noweb_valido(conexao.sessao_waha, conversa.identificador):
        raise ValueError("conversa_indisponivel")
    identificador = chat_waha or conversa.identificador
    historico, contato, grupo, agendar_anexos, limite = captura or obter_pagina_noweb(
        conexao.sessao_waha, identificador, deslocamento=deslocamento, ate=ate, pagina=pagina,
    )
    aliases = aliases_contato(contato, identificador)
    if conversa.identificador not in aliases:
        raise ValueError("conversa_noweb_ambigua")
    contato_confirmado = contato_confirma_chat(contato, identificador)
    if exigir_contato_confirmado and not grupo and not contato_confirmado:
        raise ValueError("contato_noweb_nao_confirmado")
    if contato_confirmado and not conversa.telefone:
        from app.services.central_whatsapp_contatos import telefone_confirmado_contato

        conversa.telefone = telefone_confirmado_contato(contato, identificador)
    if grupo and not conversa.nome:
        conversa.nome = grupo
    if contato_confirmado and not conversa.nome:
        nome = contato.get("name") or contato.get("pushname") or contato.get("pushName")
        if isinstance(nome, str) and nome.strip():
            conversa.nome = nome.strip()[:150]

    importadas = 0
    vistos = set()
    for item in historico:
        if not isinstance(item, dict):
            continue
        ident, texto, timestamp = item.get("id"), item.get("body"), item.get("timestamp")
        saida = item.get("fromMe")
        tem_midia = item.get("hasMedia") is True
        texto = texto if isinstance(texto, str) else ""
        if (type(saida) is not bool or not isinstance(ident, str) or not 0 < len(ident) <= 180
                or (not texto.strip() and not tem_midia) or type(timestamp) is not int):
            continue
        if captura is not None and ((desde is not None and timestamp < desde) or timestamp > ate):
            continue
        destino = item.get("to" if saida else "from")
        chat_do_id = chat_no_id_mensagem(ident, saida)
        if not destino:
            destino = chat_do_id
        if destino not in aliases or (chat_do_id is not None and chat_do_id not in aliases):
            continue
        participante = item.get("participant") if grupo else None
        if grupo and not saida and not chat_id_whatsapp_valido(chat_canonico(participante)):
            continue
        try:
            criado = datetime.fromtimestamp(timestamp, timezone.utc)
        except (OSError, ValueError, OverflowError):
            continue
        ids = ids_waha_no_chat(ident, aliases, saida=saida)
        if vistos.intersection(ids):
            continue
        vistos.update(ids)
        ack = item.get("ack")
        confirmacao = ACKS.get(ack) if saida and type(ack) is int else None
        if confirmacao and item.get("ackName", confirmacao[0]) != confirmacao[0]:
            confirmacao = None
        existente = db.query(Mensagem).filter_by(
            empresa_id=conversa.empresa_id, conversa_id=conversa.id, from_me=saida,
        ).filter(
            (Mensagem.conexao_canal_id.is_(None) | (Mensagem.conexao_canal_id == conexao.id)),
            (Mensagem.sessao_waha.is_(None) | (Mensagem.sessao_waha == conexao.sessao_waha)),
            Mensagem.central_eventos["duplicada_de"].as_string().is_(None),
            ((Mensagem.remetente != "humano") & Mensagem.mensagem_id_externo.in_(ids))
            | Mensagem.mensagem_id_waha.in_(ids),
        ).order_by(Mensagem.id).first()
        if existente is not None:
            if confirmacao and existente.status_envio in confirmacao[2]:
                existente.status_envio = confirmacao[1]
            if (agendar_anexos and tem_midia and not existente.midia_url and existente.tipo != "excluida"
                    and existente.conexao_canal_id == conexao.id and existente.sessao_waha == conexao.sessao_waha):
                agendar_midia(existente, ident)
            continue
        # Importacao historica nao chama o servico de mensagens em tempo real.
        status = confirmacao[1] if confirmacao else None
        registro = Mensagem(
            empresa_id=conversa.empresa_id, conversa_id=conversa.id,
            cliente_id=conversa.cliente_id, conexao_canal_id=conexao.id,
            remetente="historico_recuperado" if not saida and recuperar_apos is not None
            and timestamp > recuperar_apos else "historico",
            from_me=saida, texto=texto[:4096], criado_em=criado,
            mensagem_id_externo=ident, sessao_waha=conexao.sessao_waha,
            status_processamento="concluida", tipo="midia" if tem_midia else "texto",
            status_envio=status,
            central_resposta_waha=extrair_citacao_waha(item, conversa.identificador),
            central_eventos={"participante": participante} if participante else None,
        )
        db.add(registro)
        if agendar_anexos and tem_midia:
            db.flush()
            agendar_midia(registro, ident)
        importadas += 1
    if pagina:
        resultado = {"importadas": importadas, "proxima": deslocamento + limite if historico else None}
        if captura is not None and historico:
            resultado["assinatura"] = assinatura_pagina([
                item.get("id") for item in historico if isinstance(item, dict)
            ])
        return resultado
    return importadas
