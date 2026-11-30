"""Extracao conservadora do identificador retornado pelo WAHA."""

from app.services.waha_identificadores import aliases_mensagem, id_individual_waha


def extrair_id_resposta_waha(
    resposta: object,
    *,
    aceitar_aliases: bool = False,
) -> str | None:
    """Extrai ID somente de formatos explicitamente reconhecidos."""

    if not isinstance(resposta, dict):
        return None

    candidatos = []

    for campo in ("id", "messageId", "message_id"):
        valor = resposta.get(campo)

        if isinstance(valor, dict):
            valor = valor.get("_serialized")

        if isinstance(valor, str) and valor.strip():
            candidatos.append(valor.strip())

    dados = resposta.get("_data")

    if isinstance(dados, dict):
        for campo in ("id", "messageId", "message_id"):
            valor = dados.get(campo)

            if isinstance(valor, dict):
                valor = valor.get("_serialized")

            if isinstance(valor, str) and valor.strip():
                candidatos.append(valor.strip())

    if not aceitar_aliases:
        return candidatos[0] if candidatos and len(set(candidatos)) == 1 else None

    for origem in (resposta, dados):
        chave = origem.get("key") if isinstance(origem, dict) else None
        individual = chave.get("id") if isinstance(chave, dict) else None
        if isinstance(individual, str) and id_individual_waha(individual) == individual:
            candidatos.append(individual)

    compostos = [ident for ident in candidatos if id_individual_waha(ident) not in (None, ident)]
    principal = compostos[0] if compostos else candidatos[0] if candidatos else None
    equivalentes = (*aliases_mensagem(principal), id_individual_waha(principal))
    return principal if all(ident in equivalentes for ident in candidatos) else None
