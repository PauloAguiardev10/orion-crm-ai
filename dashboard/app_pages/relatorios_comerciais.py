from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

from components.graficos import grafico_distribuicao, grafico_evolucao
from components.indicadores_relatorio import COLUNAS, NOTA_COMPARACAO, Indicador, linhas_indicadores, temperatura_relatorio
from components.relatorio_comercial import botoes_relatorio
from components.seletor_periodo import campo_data, limites_periodo, seletor_periodo
from components.tabela_orion import tabela_orion
from services.empresa_contexto_service import obter_empresa_por_id
from services.followup_configuracoes_service import validar_acesso_configuracoes_followup
from services.marca_relatorio_service import marca_relatorio
from services.relatorios_comerciais_service import consultar_base, resumir


UNIDADES = {"Diária": "D", "Semanal": "W-SUN", "Mensal": "M", "Anual": "Y"}


def indicadores_comerciais(atual, anterior):
    sentidos = {"Negócios fechados": 1, "Negócios não fechados": -1, "Taxa de conversão": 1,
                "Pedidos pagos": 1, "Pedidos cancelados": -1, "Proporção de pedidos pagos": 1}
    return [Indicador(nome, valor, anterior.get(nome),
                      "taxa" if nome.startswith(("Taxa", "Proporção")) else "moeda" if nome.startswith("Valor") else "quantidade",
                      sentidos.get(nome, 1 if nome.startswith("Valor") else 0))
            for nome, valor in atual.items()]


def _rotulo_periodo(periodo):
    if not periodo:
        return "Sem comparação"
    if not periodo[0]:
        return "Todo o período"
    return " a ".join(d.strftime("%d/%m/%Y") for d in periodo)


def _mostrar_tabela(nome, colunas, linhas):
    if linhas:
        tabela_orion(nome, [dict(zip(colunas, linha)) for linha in linhas], colunas=colunas)
    else:
        st.caption("Sem registros para este recorte.")


def render_relatorio_comercial(categoria, acesso, laboratorio):
    validar_acesso_configuracoes_followup(**acesso)
    empresa = obter_empresa_por_id(acesso["empresa_id"])
    try:
        fuso = ZoneInfo(empresa["timezone"] if empresa else "America/Fortaleza")
    except ZoneInfoNotFoundError:
        fuso = ZoneInfo("America/Fortaleza")
    agora = datetime.now(fuso)
    prefixo = f"orion_analytics_{acesso['empresa_id']}_{categoria}"
    pedidos = categoria == "Pedidos e Vendas"
    criterio = ("Data de cadastro do pedido e situação de pagamento atual." if pedidos
                else "Data de entrada do lead e situação comercial atual.")
    st.subheader(categoria)
    st.caption(criterio)
    a, b = st.columns(2)
    with a:
        opcao = seletor_periodo(f"{prefixo}_principal", "Período analisado")
    with b:
        comparar = st.checkbox("Comparar com outro intervalo", key=f"{prefixo}_comparar")
        if comparar:
            c, d = st.columns(2)
            de = campo_data(c, "Início da comparação", f"{prefixo}_de")
            ate = campo_data(d, "Fim da comparação", f"{prefixo}_ate")
    unidade = st.selectbox("Evolução", tuple(UNIDADES), index=2, key=f"{prefixo}_unidade")
    try:
        principal = limites_periodo(opcao[0], agora.date(), *opcao[1:])
        comparacao = limites_periodo("Período personalizado", agora.date(), de, ate) if comparar else None
    except ValueError as erro:
        st.info(str(erro))
        return
    base = consultar_base(categoria, principal, comparacao, fuso, **acesso)
    if base.attrs.get("sem_coluna_data"):
        st.info("A tabela de pedidos deste ambiente não registra a data de cadastro. "
                "Os recortes por data só incluem pedidos com data registrada.")
    elif base["data"].isna().any():
        st.caption("Os recortes por data excluem registros sem data informada.")
    atual, serie, grupos, detalhes = resumir(base, principal, categoria, UNIDADES[unidade])
    anterior, serie_comparada, grupos_comparados, detalhes_comparados = (
        resumir(base, comparacao, categoria, UNIDADES[unidade]) if comparacao else ({}, (), {}, None)
    )
    indicadores = indicadores_comerciais(atual, anterior)
    linhas = linhas_indicadores(indicadores)
    for coluna, (rotulo, valor, _, _, relativo, pontos) in zip(st.columns(len(linhas)), linhas):
        delta = pontos if pontos != "—" else relativo
        coluna.metric(rotulo, valor, delta=None if delta == "—" else delta, delta_color="off")
    if comparacao:
        _mostrar_tabela("Comparativo de indicadores", COLUNAS, linhas)
        st.caption(NOTA_COMPARACAO)
    if serie or serie_comparada:
        st.markdown("**Evolução dos registros**")
        grafico_evolucao(serie, serie_comparada, ("Data", *tuple(atual)[:2]))
    else:
        st.info("Nenhum registro com data encontrada nos intervalos selecionados.")
    campos = tuple(atual)[:2]
    secoes = {"Evolução": (("Data", *campos), serie)}
    for grupo, registros in grupos.items():
        grafico_distribuicao(grupo, registros, grupos_comparados.get(grupo, ()), campos[0])
    for nome, grupos_periodo in (("", grupos), (" comparado", grupos_comparados)):
        for grupo, registros in grupos_periodo.items():
            colunas = (grupo, *campos)
            if grupo == "Temperatura":
                registros = tuple((temperatura_relatorio(r[0]), *r[1:]) for r in registros)
            st.markdown(f"**{grupo}{' · período comparado' if nome else ''}**")
            _mostrar_tabela(grupo + nome, colunas, registros)
            secoes[f"{grupo}{nome}"] = colunas, registros
    if comparacao:
        secoes["Evolução comparada"] = ("Data", *campos), serie_comparada
        secoes["Detalhes comparados"] = detalhes_comparados
    secoes["Detalhes"] = detalhes
    if st.button("Preparar relatórios", type="primary", key=f"{prefixo}_exportar"):
        empresa_marca, logo = marca_relatorio(acesso)
        contexto = {
            "Empresa": empresa_marca,
            "Período analisado": _rotulo_periodo(principal),
            "Período comparado": _rotulo_periodo(comparacao),
            "Critério": criterio,
            "Filtros": f"{categoria} · evolução {unidade.lower()}",
            "Apuração": f"{agora:%d/%m/%Y %H:%M} · {fuso.key}",
        }
        if laboratorio:
            contexto["Ambiente"] = "Laboratório · dados de homologação"
        if base.attrs.get("sem_coluna_data"):
            contexto["Dados de data"] = "O banco deste ambiente não registra a data de cadastro dos pedidos."
        botoes_relatorio(f"Relatório · {categoria}", contexto, secoes, indicadores, "orion-analytics", logo)
