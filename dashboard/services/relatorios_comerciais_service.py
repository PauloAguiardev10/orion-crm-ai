"""Consultas e agregações comerciais por empresa e data de entrada."""

from datetime import datetime, time, timedelta, timezone

import pandas as pd

from services.followup_configuracoes_service import validar_acesso_configuracoes_followup
from services.leads_service import carregar_leads, resultados_leads
from services.pedidos_service import listar_pedidos


CATEGORIAS = {
    "Leads": (("temperatura", "Temperatura"), ("origem", "Origem")),
    "Funil Comercial": (("situacao", "Etapa atual"),),
    "Vendedores e Especialistas": (("responsavel", "Responsável"),),
    "Serviços e Canais": (("produto", "Serviço"), ("canal", "Canal")),
    "Resultados e Conversões": (("situacao", "Situação atual"), ("motivo_perda", "Motivo da perda")),
    "Pedidos e Vendas": (("situacao", "Situação atual do pedido"), ("pagamento", "Situação do pagamento")),
}

def _limites_utc(periodo, fuso):
    inicio, fim = periodo
    limites = inicio, fim + timedelta(days=1) if fim else None
    return tuple(datetime.combine(d, time.min, fuso).astimezone(timezone.utc).replace(tzinfo=None)
                 if d else None for d in limites)


def _texto(dados, campo, padrao="Não informado"):
    serie = dados.get(campo, pd.Series(pd.NA, index=dados.index, dtype="string"))
    serie = serie.astype("string").str.strip()
    return serie.mask(serie.str.casefold().isin({"", "none", "nan", "n/a", "empty"})).fillna(padrao)


def _numero(dados, campo):
    return pd.to_numeric(dados.get(campo, pd.Series(0, index=dados.index)), errors="coerce").fillna(0)


def _base(dados, pedidos, fuso):
    base = pd.DataFrame(index=dados.index)
    base.attrs.update(dados.attrs)
    base["data"] = pd.to_datetime(dados["criado_em"], utc=True, errors="coerce").dt.tz_convert(fuso)
    if pedidos:
        base["cliente"] = _texto(dados, "cliente_nome" if "cliente_nome" in dados else "cliente")
        base["produto"] = _texto(dados, "produto_nome" if "produto_nome" in dados else "produto")
        base["situacao"] = _texto(dados, "status_pedido" if "status_pedido" in dados else "status")
        base["pagamento"] = _texto(dados, "status_pagamento")
        cancelado = base["situacao"].str.casefold().eq("cancelado")
        base["positivo"] = base["pagamento"].str.casefold().eq("pago") & ~cancelado
        base["negativo"] = cancelado
        base["valor"] = _numero(dados, "valor_total")
    else:
        for campo in ("nome", "temperatura", "origem", "responsavel", "produto", "canal", "motivo_perda"):
            base[campo] = _texto(dados, campo, "Sem motivo informado" if campo == "motivo_perda" else "Não informado")
        base["cliente"] = base["nome"]
        base["situacao"] = _texto(dados, "status", "Aguardando atendimento")
        base["positivo"], base["negativo"] = resultados_leads(base["situacao"])
        base["valor"] = _numero(dados, "valor_negocio")
    return base


def consultar_base(categoria, principal, comparacao, fuso, **acesso):
    validar_acesso_configuracoes_followup(**acesso)
    if categoria not in CATEGORIAS:
        raise ValueError("Categoria indisponível.")
    pedidos = categoria == "Pedidos e Vendas"
    uniao = principal
    if comparacao and principal[0]:
        uniao = min(principal[0], comparacao[0]), max(principal[1], comparacao[1])
    faixa = _limites_utc(uniao, fuso)
    empresa = acesso["empresa_id"]
    dados = listar_pedidos(empresa, faixa=faixa, somente_leitura=True) if pedidos else carregar_leads(
        empresa, faixa=faixa, analitico=True,
    )
    return _base(dados, pedidos, fuso)


def resumir(base, periodo, categoria, unidade):
    inicio, fim = periodo
    if inicio:
        base = base[base["data"].dt.date.between(inicio, fim)]
    pedidos = categoria == "Pedidos e Vendas"
    quantidade, positivo, negativo = len(base), int(base["positivo"].sum()), int(base["negativo"].sum())
    indicadores = {
        "Pedidos cadastrados" if pedidos else "Leads recebidos": quantidade,
        "Pedidos pagos" if pedidos else "Negócios fechados": positivo,
        "Pedidos cancelados" if pedidos else "Negócios não fechados": negativo,
        "Proporção de pedidos pagos" if pedidos else "Taxa de conversão": positivo / quantidade if quantidade else None,
        "Valor dos pedidos pagos" if pedidos else "Valor dos negócios fechados": float(base.loc[base["positivo"], "valor"].sum()),
    }
    agrupamento = base["data"].dt.tz_localize(None).dt.to_period(unidade).dt.start_time
    serie = tuple((data.strftime("%d/%m/%Y"), len(grupo), int(grupo["positivo"].sum()))
                  for data, grupo in base.groupby(agrupamento, sort=True))
    distribuicoes = {}
    for campo, titulo in CATEGORIAS[categoria]:
        dados = base[base["negativo"]] if campo == "motivo_perda" else base
        distribuicoes[titulo] = tuple((chave, len(grupo), int(grupo["positivo"].sum()))
                                      for chave, grupo in dados.groupby(campo, sort=True))
    detalhe_campos = dict(CATEGORIAS[categoria])
    detalhe_campos.setdefault("situacao", "Situação")
    if pedidos:
        detalhe_campos.setdefault("produto", "Produto")
    detalhes = tuple(
        (linha.data.strftime("%d/%m/%Y %H:%M") if pd.notna(linha.data) else "—", linha.cliente,
         *(getattr(linha, campo) for campo in detalhe_campos), float(linha.valor))
        for linha in base.sort_values("data", ascending=False).itertuples()
    )
    return indicadores, serie, distribuicoes, (("Entrada", "Cliente", *detalhe_campos.values(), "Valor (R$)"), detalhes)
