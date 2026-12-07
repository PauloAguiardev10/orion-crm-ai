"""Apresentação comum dos indicadores apurados no Analytics."""

from dataclasses import dataclass


COLUNAS = ("Indicador", "Analisado", "Comparado", "Diferença", "Variação %", "Diferença em p.p.")
TRACO = "—"
NOTA_COMPARACAO = "A variação percentual fica indisponível quando a base comparada é zero. Diferenças entre taxas são exibidas em pontos percentuais."


@dataclass(frozen=True)
class Indicador:
    nome: str
    atual: float | int | None
    anterior: float | int | None = None
    tipo: str = "quantidade"
    direcao: int = 0
    descricao: str = ""


DESCRICOES = {
    "Agendamentos": "Tentativas agendadas no intervalo.",
    "Envios confirmados": "Mensagens aceitas pelo transporte.",
    "Leads recuperados": "Clientes que voltaram a responder.",
    "Taxa de recuperação": "Recuperados entre os clientes contatados.",
    "Leads recebidos": "Clientes que entraram no período.",
    "Negócios fechados": "Leads com negócio marcado como fechado.",
    "Negócios não fechados": "Leads com negócio marcado como não fechado.",
    "Taxa de conversão": "Negócios fechados entre os leads recebidos.",
    "Pedidos cadastrados": "Pedidos registrados no período.",
    "Pedidos pagos": "Pedidos pagos e não cancelados.",
    "Pedidos cancelados": "Pedidos marcados como cancelados.",
    "Proporção de pedidos pagos": "Pedidos pagos e não cancelados entre os cadastrados.",
}


def descricao_indicador(indicador):
    return indicador.descricao or DESCRICOES.get(indicador.nome, "")


def variacao_visual(indicador):
    _, _, absoluta, relativa, pontos = valores(indicador)
    diferenca = pontos if indicador.tipo == "taxa" else absoluta
    if diferenca is None:
        return "", "neutro"
    if not diferenca:
        return "Estável", "neutro"
    direcao = 1 if diferenca > 0 else -1
    sinal = direcao * indicador.direcao
    cor = "favoravel" if sinal > 0 else "atencao" if sinal < 0 else "neutro"
    tipo = "pontos" if pontos is not None else indicador.tipo
    rotulo = "Aumento" if direcao > 0 else "Redução"
    texto = f"{rotulo} de {valor_br(abs(diferenca), tipo)}"
    if relativa is not None and pontos is None:
        texto += f" ({valor_br(abs(relativa), 'taxa')})"
    return texto, cor


def temperatura_relatorio(valor):
    texto = str(valor or "").strip()
    return {
        "hot": "Quente", "quente": "Quente", "warm": "Morna", "morno": "Morna", "morna": "Morna",
        "cold": "Fria", "frio": "Fria", "fria": "Fria", "não classificada": "Não classificada",
        "não informado": "Não classificada", "": "Não classificada",
    }.get(texto.casefold(), texto)


def numero_br(valor, casas=0, sinal=False):
    return format(valor, f"{'+' if sinal and valor else ''},.{casas}f").translate(str.maketrans(".,", ",."))


def valor_br(valor, tipo, sinal=False):
    if valor is None:
        return TRACO
    if tipo == "taxa":
        return f"{numero_br(valor * 100, 1, sinal)}%"
    if tipo == "moeda":
        prefixo = "−" if valor < 0 else "+" if sinal and valor else ""
        return f"{prefixo}R$ {numero_br(abs(valor), 2)}"
    if tipo == "pontos":
        return f"{numero_br(valor, 1, sinal)} p.p."
    return numero_br(valor, 0, sinal)


def valores(indicador):
    a, b = indicador.atual, indicador.anterior
    diferenca = a - b if a is not None and b is not None else None
    relativo = diferenca / abs(b) if diferenca is not None and b else None
    pontos = diferenca * 100 if diferenca is not None and indicador.tipo == "taxa" else None
    return a, b, diferenca if indicador.tipo != "taxa" else None, relativo, pontos


def linhas_indicadores(indicadores):
    linhas = []
    for i in indicadores:
        a, b, dif, relativo, pontos = valores(i)
        linhas.append((i.nome, valor_br(a, i.tipo), valor_br(b, i.tipo), valor_br(dif, i.tipo, True),
                       valor_br(relativo, "taxa", True), valor_br(pontos, "pontos", True)))
    return linhas


def resumo_executivo(indicadores, comparativo):
    itens = list(indicadores[:4])
    if not itens:
        return "Nenhum indicador disponível para este recorte."
    volume = itens[0]
    if volume.atual == 0:
        frase = f"O recorte ficou sem registros para o indicador {volume.nome.lower()}."
    elif volume.atual is None:
        frase = f"O indicador {volume.nome.lower()} está indisponível neste recorte."
    else:
        frase = f"No período analisado, foram registrados {valor_br(volume.atual, volume.tipo)} {volume.nome.lower()}."
    taxa = next((i for i in itens if i.tipo == "taxa" and i.atual is not None), None)
    if taxa:
        frase += f" A {taxa.nome.lower()} foi de {valor_br(taxa.atual, taxa.tipo)}."
    if comparativo:
        destaque = taxa if taxa and taxa.anterior is not None else volume
        mudanca, _ = variacao_visual(destaque)
        if mudanca == "Estável":
            frase += f" Em relação ao período comparado, {destaque.nome.lower()} manteve o mesmo valor."
        elif mudanca:
            frase += f" Na comparação, houve {mudanca.lower()} em {destaque.nome.lower()}."
        else:
            frase += " Faltam dados comparáveis para medir a diferença."
    return frase
