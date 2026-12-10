from calendar import monthrange
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from components.graficos import grafico_evolucao
from components.indicadores_relatorio import COLUNAS, NOTA_COMPARACAO, Indicador, linhas_indicadores, temperatura_relatorio
from components.relatorio_comercial import botoes_relatorio
from components.tabela_orion import tabela_orion
from components.seletor_periodo import campo_data, limites_periodo, seletor_periodo
from services.followup_analise_service import analisar_followup, vendedores_analise
from services.marca_relatorio_service import marca_relatorio


AGRUPAMENTOS = {"Diária": "day", "Semanal": "week", "Mensal": "month", "Anual": "year"}
MEDIDAS = {
    "agendamentos": "Agendamentos", "enviados": "Envios confirmados", "em_aberto": "Em aberto",
    "cancelados": "Cancelados", "falhas": "Falhas", "inconclusivos": "Inconclusivos",
    "leads_contatados": "Leads contatados", "recuperados": "Leads recuperados", "taxa": "Taxa de recuperação",
}
SITUACOES = {
    "enviado": "Enviado", "cancelado": "Cancelado", "pendente": "Pendente", "processando": "Em processamento",
    "falha": "Falha", "inconclusivo": "Inconclusivo", "pausado": "Pausado",
}


def _percentual(valor):
    return "—" if valor is None else f"{valor:.1%}".replace(".", ",")


def _variacao(atual, anterior, chave):
    if chave == "taxa":
        if atual is None or anterior is None:
            return "—"
        pontos = f"{(atual - anterior) * 100:+.1f}".replace(".", ",")
        return f"{pontos} p.p."
    return _percentual((atual - anterior) / anterior if anterior else None)


def intervalo_comparativo(tipo, principal, hoje, personalizado=None):
    if tipo == "Sem comparação":
        return None
    if tipo == "Período personalizado":
        return personalizado
    if tipo == "Mês anterior":
        ref = principal[1] or hoje
        ultimo = ref.replace(day=1) - timedelta(days=1)
        return ultimo.replace(day=1), ultimo
    if principal[0] is None:
        raise ValueError("Selecione um período com início e fim para comparar com o ano anterior.")
    return tuple(d.replace(year=d.year - 1, day=min(d.day, monthrange(d.year - 1, d.month)[1])) for d in principal)


def _periodo_texto(periodo):
    if periodo is None:
        return "Sem comparação"
    if periodo[0] is None:
        return "Todo o período"
    return " a ".join(d.strftime("%d/%m/%Y") for d in periodo)


def _data_hora(valor, fuso):
    return valor.astimezone(fuso).strftime("%d/%m/%Y %H:%M") if valor else "—"


def _serie(resultado):
    return [(r["periodo"].strftime("%d/%m/%Y"), r["enviados"], r["recuperados"], r["agendamentos"])
            for r in resultado["serie"]]


def indicadores_followup(atual, anterior):
    principais = ("agendamentos", "enviados", "recuperados", "taxa")
    chaves = dict.fromkeys((*principais, *MEDIDAS))
    sentidos = {"recuperados": 1, "taxa": 1, "falhas": -1, "inconclusivos": -1}
    return [Indicador(MEDIDAS[chave], atual["totais"][chave], anterior["totais"][chave] if anterior else None,
                      "taxa" if chave == "taxa" else "quantidade", sentidos.get(chave, 0)) for chave in chaves]


def montar_relatorio(atual, anterior, fuso):
    secoes = {}
    for sufixo, resultado in (("", atual), (" comparado", anterior)):
        if resultado is None:
            continue
        secoes[f"Evolução{sufixo}"] = (("Início do intervalo", "Enviados", "Recuperados", "Agendamentos"), _serie(resultado))
        secoes[f"Vendedores{sufixo}"] = (
            ("Vendedor", "Agendamentos", "Enviados", "Leads contatados", "Recuperados", "Taxa"),
            [(r["vendedor"], r["agendamentos"], r["enviados"], r["leads_contatados"], r["recuperados"], _percentual(r["taxa"]))
             for r in resultado["vendedores"]],
        )
        if resultado["detalhes"]:
            secoes[f"Detalhes{sufixo}"] = (
                ("Cliente", "Vendedor", "Temperatura", "Modalidade", "Situação", "Agendado para", "Enviado em", "Resposta"),
                [(r["cliente"] or "—", r["vendedor"], temperatura_relatorio(r["temperatura"]),
                  "Manual" if r["modalidade"] == "manual" else "Automático",
                  SITUACOES.get(r["status"], "—"), _data_hora(r["agendado_para"], fuso),
                  _data_hora(r["enviado_em"], fuso), _data_hora(r["resposta_em"], fuso)) for r in resultado["detalhes"]],
            )
    return secoes


def _indicadores(atual, anterior=None):
    for i, (chave, rotulo) in enumerate(MEDIDAS.items()):
        if i % 3 == 0:
            colunas = st.columns(3)
        valor = atual["totais"][chave]
        delta = _variacao(valor, anterior["totais"][chave], chave) if anterior else None
        colunas[i % 3].metric(rotulo, _percentual(valor) if chave == "taxa" else valor,
                              delta=None if delta == "—" else delta,
                              delta_color="inverse" if chave in {"falhas", "cancelados", "inconclusivos"} else "normal")
    st.caption("Recuperação significa resposta do cliente após o envio. A taxa divide os leads recuperados pelos leads contatados.")


def render_operacao(config, acesso):
    fuso = config["fuso_horario"] if config else "America/Sao_Paulo"
    st.subheader("Indicadores operacionais")
    try:
        resultado = analisar_followup(**acesso, periodo=(None, None), fuso=fuso, apurado=datetime.now(ZoneInfo(fuso)),
                                     unidade="month", somente_totais=True)
    except Exception:
        st.error("Não foi possível consultar os indicadores operacionais desta empresa.")
        return
    _indicadores(resultado)
    if not resultado["totais"]["agendamentos"]:
        st.info("Nenhum Follow-up agendado para esta empresa.")


def render_analise(config, acesso, laboratorio):
    st.subheader("Desempenho do Follow-up")
    nome_fuso = config["fuso_horario"] if config else "America/Sao_Paulo"
    fuso = ZoneInfo(nome_fuso)
    agora = datetime.now(fuso)
    prefixo = f"analise_followup_{acesso['empresa_id']}"
    try:
        vendedores = vendedores_analise(**acesso)
    except Exception:
        st.error("Não foi possível consultar as opções da empresa.")
        return
    a, b = st.columns(2)
    with a:
        periodo = seletor_periodo(prefixo, "Período analisado")
    with b:
        tipo = st.selectbox("Comparar com", ("Sem comparação", "Mês anterior", "Mesmo período do ano anterior",
                                             "Período personalizado"), key=f"{prefixo}_comparar")
        de = ate = ""
        if tipo == "Período personalizado":
            ref1, ref2 = st.columns(2)
            de = campo_data(ref1, "Início da comparação", f"{prefixo}_comparacao_de")
            ate = campo_data(ref2, "Fim da comparação", f"{prefixo}_comparacao_ate")
    a, b, c, d = st.columns(4)
    vendedor = a.selectbox("Vendedor", [None, *dict.fromkeys(vendedores)], format_func=lambda x: x or "Todos",
                            key=f"{prefixo}_vendedor")
    temperatura = b.selectbox("Temperatura", ("Todas", "Quente", "Morna", "Fria", "Não classificada"), key=f"{prefixo}_temp")
    modalidade = c.selectbox("Modalidade", ("Todas", "Automático", "Manual"), key=f"{prefixo}_modo")
    granularidade = d.selectbox("Evolução", list(AGRUPAMENTOS), index=2, key=f"{prefixo}_grupo")
    try:
        principal = limites_periodo(periodo[0], agora.date(), *periodo[1:])
        personalizado = limites_periodo(tipo, agora.date(), de, ate) if tipo == "Período personalizado" else None
        comparativo = intervalo_comparativo(tipo, principal, agora.date(), personalizado)
    except ValueError as erro:
        st.info(str(erro))
        return

    chave_exportar = f"{prefixo}_preparar"
    preparar = st.session_state.pop(chave_exportar, False)
    argumentos = dict(**acesso, fuso=nome_fuso, apurado=agora, unidade=AGRUPAMENTOS[granularidade], detalhes=preparar,
                     vendedor=vendedor, temperatura=temperatura.lower() if temperatura != "Todas" else None,
                     modalidade={"Automático": "automatico", "Manual": "manual"}.get(modalidade))
    try:
        atual = analisar_followup(periodo=principal, **argumentos)
        anterior = analisar_followup(periodo=comparativo, **argumentos) if comparativo else None
    except Exception:
        st.error("Não foi possível calcular os indicadores desta empresa.")
        return
    _indicadores(atual, anterior)
    if not atual["totais"]["agendamentos"]:
        st.info("Nenhum Follow-up encontrado para os filtros selecionados.")
    if atual["serie"] or anterior and anterior["serie"]:
        st.markdown("**Evolução dos envios e das recuperações**")
        grafico_evolucao(_serie(atual), _serie(anterior) if anterior else (), ("Data", "Enviados", "Recuperados"))
    secoes = montar_relatorio(atual, anterior, fuso)
    for nome in ("Vendedores", "Vendedores comparado"):
        if nome in secoes and secoes[nome][1]:
            cols, rows = secoes[nome]
            st.markdown("**Desempenho por vendedor**" if nome == "Vendedores" else "**Vendedores · período comparado**")
            tabela_orion(nome, [dict(zip(cols, row)) for row in rows], colunas=cols)
    if anterior:
        rows = linhas_indicadores(indicadores_followup(atual, anterior))
        tabela_orion("Comparativo de indicadores", [dict(zip(COLUNAS, row)) for row in rows], colunas=COLUNAS)
        st.caption(NOTA_COMPARACAO)
    st.button("Preparar relatórios", type="primary", key=f"{prefixo}_exportar",
              on_click=st.session_state.__setitem__, args=(chave_exportar, True))
    if preparar:
        try:
            empresa, logo = marca_relatorio(acesso)
            contexto = {
                "Empresa": empresa,
                "Período analisado": _periodo_texto(principal),
                "Período comparado": _periodo_texto(comparativo),
                "Filtros": f"{vendedor or 'Todos os vendedores'} · temperatura {temperatura.lower()} · "
                           f"modalidade {modalidade.lower()} · evolução {granularidade.lower()}",
                "Como interpretar": "Um lead é recuperado quando o cliente volta a responder após o Follow-up. A resposta, por si só, não comprova uma compra.",
                "Apuração": f"{_data_hora(agora, fuso)} · {nome_fuso}",
            }
            if laboratorio:
                contexto["Ambiente"] = "Laboratório · dados fictícios e envios simulados"
            botoes_relatorio("Relatório de Follow-up", contexto, secoes, indicadores_followup(atual, anterior), "follow-up", logo)
        except Exception:
            st.error("Não foi possível gerar os relatórios com os filtros selecionados.")
