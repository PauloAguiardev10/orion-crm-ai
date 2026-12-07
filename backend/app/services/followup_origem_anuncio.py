"""Extrai a atribuição Click-to-WhatsApp de uma entrada autenticada da WAHA."""


def _objeto(valor):
    return valor if isinstance(valor, dict) else {}


def extrair_anuncio_ctwa_waha(mensagem: dict) -> str | None:
    dados = _objeto(mensagem.get("_data"))
    referencias = [mensagem.get("referral"), dados.get("referral")]
    # NOWEB e GOWS expõem a mensagem do protocolo dentro de _data.
    for chave in ("message", "Message"):
        for conteudo in _objeto(dados.get(chave)).values():
            contexto = _objeto(_objeto(conteudo).get("contextInfo"))
            referencias.append(contexto.get("externalAdReply"))

    anuncios = set()
    for valor in referencias:
        referencia = _objeto(valor)
        origem = referencia.get("sourceType", referencia.get("source_type"))
        anuncio = referencia.get("sourceId", referencia.get("source_id"))
        clique = referencia.get("ctwaClid", referencia.get("ctwa_clid"))
        if isinstance(anuncio, (str, int)) and not isinstance(anuncio, bool):
            anuncio = str(anuncio).strip()
        if (
            isinstance(origem, str) and origem.strip().lower() == "ad"
            and isinstance(anuncio, str) and anuncio.isascii() and anuncio.isdecimal()
            and 0 < len(anuncio) <= 180
            and isinstance(clique, str) and 0 < len(clique) <= 2048
            and all(c.isascii() and (c.isalnum() or c in "-_+/=") for c in clique)
        ):
            anuncios.add(anuncio)

    return next(iter(anuncios)) if len(anuncios) == 1 else None
