import base64
import os
import re
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

import requests

from app.services.waha_destino import ConfiguracaoWahaInvalida, resolver_waha
from app.services.followup_ids_waha import extrair_id_resposta_waha
from app.services.waha_identificadores import chat_no_id_mensagem


LIMITE_MIDIA = 8 * 1024 * 1024
FORMATOS = {
    "image/jpeg": ("imagem", "sendImage", (".jpg", ".jpeg")),
    "image/png": ("imagem", "sendImage", (".png",)),
    "image/webp": ("figurinha", "sendSticker", (".webp",)),
    "audio/ogg": ("audio", "sendVoice", (".ogg", ".opus")),
    "video/mp4": ("video", "sendVideo", (".mp4",)),
    "application/pdf": ("documento", "sendFile", (".pdf",)),
}
NOME_SEGURO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9 ._()-]{0,119}")
CHAVE_SEGURA = re.compile(r"[0-9a-f]{32}")
MIME_VOZ = "audio/ogg; codecs=opus"


def midia_ativa():
    return os.getenv("ORION_CENTRAL_WHATSAPP_MIDIA_ATIVA") == "1"


def validar_midia(nome, mime, dados):
    mime = mime.partition(";")[0].strip().lower()
    extensao = Path(nome).suffix.lower()
    if mime in ("", "application/octet-stream"):
        mime = next((tipo for tipo, formato in FORMATOS.items() if extensao in formato[2]), "")
    if mime == "audio/opus":
        mime = "audio/ogg"
    if mime == "application/mp4":
        mime = "video/mp4"
    formato = FORMATOS.get(mime)
    if not formato or not NOME_SEGURO.fullmatch(nome):
        raise ValueError("formato_ou_nome_invalido")
    if extensao not in formato[2]:
        raise ValueError("extensao_incompativel")
    if not 0 < len(dados) <= LIMITE_MIDIA:
        raise ValueError("tamanho_midia_invalido")
    assinatura = {
        "image/jpeg": dados.startswith(b"\xff\xd8\xff"),
        "image/png": dados.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": dados.startswith(b"RIFF") and dados[8:12] == b"WEBP"
                     and dados[12:16] in (b"VP8 ", b"VP8L", b"VP8X"),
        "audio/ogg": dados.startswith(b"OggS") and dados[28:36] == b"OpusHead",
        "video/mp4": dados[4:8] == b"ftyp",
        "application/pdf": dados.startswith(b"%PDF-"),
    }
    if not assinatura[mime]:
        raise ValueError("conteudo_incompativel")
    return mime


def caminho_midia(empresa_id, referencia):
    chave, separador, nome = (referencia or "").partition(":")
    if (type(empresa_id) is not int or empresa_id <= 0 or not separador
        or not CHAVE_SEGURA.fullmatch(chave) or not NOME_SEGURO.fullmatch(nome)):
        raise ValueError("referencia_invalida")
    raiz = os.getenv("ORION_CENTRAL_WHATSAPP_MIDIA_DIR")
    if not raiz or not Path(raiz).is_absolute():
        raise ValueError("armazenamento_indisponivel")
    diretorio = Path(raiz).resolve() / str(empresa_id)
    caminho = diretorio / chave
    if diretorio.is_symlink() or caminho.is_symlink():
        raise ValueError("referencia_invalida")
    return caminho, nome


def guardar_midia(empresa_id, nome, dados):
    referencia = f"{uuid4().hex}:{nome}"
    caminho, _ = caminho_midia(empresa_id, referencia)
    caminho.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporario = caminho.with_suffix(".tmp")
    try:
        descritor = os.open(temporario, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(descritor, "wb") as arquivo:
            arquivo.write(dados)
        temporario.replace(caminho)
    finally:
        temporario.unlink(missing_ok=True)
    return referencia


class ErroHTTPArquivoWaha(ValueError):
    def __init__(self, status):
        super().__init__("midia_indisponivel")
        self.status = status


def baixar_midia_waha(midia, *, sessao, mensagem_id, timeout=(3, 8)):
    mime = str(midia.get("mimetype") or "").partition(";")[0].strip().lower()
    if mime == "application/mp4":
        mime = "video/mp4"
    if mime not in FORMATOS or midia.get("error"):
        raise ValueError("formato_indisponivel")
    # Reconstrói a URL com a origem configurada e aceita apenas o arquivo
    # do próprio evento, no caminho de mídia documentado pela WAHA.
    try:
        rota = resolver_waha(sessao)
    except ConfiguracaoWahaInvalida as erro:
        raise ValueError("transporte_indisponivel") from erro
    sessao = rota.sessao
    segmentos = unquote(urlsplit(midia.get("url") or "").path).split("/")
    if segmentos[:3] != ["", "api", "files"] or len(segmentos) not in (4, 5):
        raise ValueError("caminho_midia_invalido")
    nome_waha = segmentos[-1]
    id_arquivo = Path(nome_waha).stem
    id_individual = None
    if len(segmentos) == 5 and isinstance(mensagem_id, str):
        chat = chat_no_id_mensagem(mensagem_id, mensagem_id.startswith("true_"))
        if chat and "@" in chat:
            id_individual = mensagem_id.split("_", 2)[2]
    if (len(segmentos) == 5 and (
        segmentos[3] != sessao or not re.fullmatch(r"[a-zA-Z0-9_-]+", sessao)
    )) or (
        id_arquivo not in (mensagem_id, id_individual)
        or not re.fullmatch(r"[a-zA-Z0-9_@.-]+", nome_waha)
    ):
        raise ValueError("arquivo_waha_divergente")
    nome = midia.get("filename")
    if not isinstance(nome, str) or not NOME_SEGURO.fullmatch(nome):
        nome = "anexo" + FORMATOS[mime][2][0]
    if not rota.chave_api:
        raise ValueError("transporte_indisponivel")
    destino = "/".join(quote(seg, safe="") for seg in segmentos)
    dados = bytearray()
    with requests.get(
        rota.origem + destino, headers=rota.headers, stream=True,
        allow_redirects=False, timeout=timeout,
    ) as resposta:
        if resposta.status_code != 200:
            raise ErroHTTPArquivoWaha(resposta.status_code)
        for bloco in resposta.iter_content(chunk_size=65536):
            if len(dados) + len(bloco) > LIMITE_MIDIA:
                raise ValueError("tamanho_midia_invalido")
            dados.extend(bloco)
    return nome, validar_midia(nome, mime, dados), bytes(dados)


def enviar_midia_waha(sessao, chat_id, legenda, *, nome, mime, dados, id_previo=None):
    try:
        rota = resolver_waha(sessao)
    except ConfiguracaoWahaInvalida:
        return False, "falha_envio", None
    if not rota.chave_api:
        return False, "falha_envio", None
    tipo, endpoint, _ = FORMATOS[mime]
    corpo = {
        "session": rota.sessao, "chatId": chat_id,
        "file": {
            "mimetype": MIME_VOZ if tipo == "audio" else mime,
            "filename": nome, "data": base64.b64encode(dados).decode("ascii"),
        },
    }
    if tipo == "audio" and (rota.engine or "").upper() == "GOWS":
        corpo["convert"] = True
    if legenda and tipo not in ("audio", "figurinha"):
        corpo["caption"] = legenda
    if id_previo:
        corpo["id"] = id_previo
    try:
        resposta = requests.post(
            f"{rota.origem}/api/{endpoint}", json=corpo, headers=rota.headers,
            timeout=(3, 20), allow_redirects=False,
        )
        if resposta.status_code >= 500 or 300 <= resposta.status_code < 400:
            return False, "timeout_envio_inconclusivo", None
        resposta.raise_for_status()
        mensagem_id = extrair_id_resposta_waha(resposta.json(), aceitar_aliases=True)
        if not mensagem_id:
            return False, "timeout_envio_inconclusivo", None
        return True, None, mensagem_id
    except (requests.Timeout, requests.ConnectionError, ValueError):
        return False, "timeout_envio_inconclusivo", None
    except requests.RequestException:
        return False, "falha_envio", None
