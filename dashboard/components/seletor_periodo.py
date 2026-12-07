from datetime import date, datetime, timedelta

import streamlit as st


PERIODOS = (
    "Hoje", "Ontem", "Últimos 7 dias", "Últimos 15 dias", "Últimos 30 dias",
    "Este mês", "Mês anterior", "Este trimestre", "Este ano",
    "Todo o período", "Período personalizado",
)


def limites_periodo(opcao, hoje, inicio="", fim=""):
    primeiro_mes = hoje.replace(day=1)
    if opcao == "Hoje":
        return hoje, hoje
    if opcao == "Ontem":
        ontem = hoje - timedelta(days=1)
        return ontem, ontem
    if opcao.startswith("Últimos "):
        return hoje - timedelta(days=int(opcao.split()[1]) - 1), hoje
    if opcao == "Este mês":
        return primeiro_mes, hoje
    if opcao == "Mês anterior":
        ultimo = primeiro_mes - timedelta(days=1)
        return ultimo.replace(day=1), ultimo
    if opcao == "Este trimestre":
        return hoje.replace(month=((hoje.month - 1) // 3) * 3 + 1, day=1), hoje
    if opcao == "Este ano":
        return date(hoje.year, 1, 1), hoje
    if opcao == "Todo o período":
        return None, None
    try:
        de, ate = (datetime.strptime(valor.strip(), "%d/%m/%Y").date() for valor in (inicio, fim))
    except ValueError:
        raise ValueError("Informe as duas datas no formato DD/MM/AAAA.") from None
    if de > ate:
        raise ValueError("A data inicial deve ser anterior ou igual à data final.")
    return de, ate


def seletor_periodo(chave, rotulo="Período", *, sempre_datas=False):
    escolha = st.selectbox(rotulo, PERIODOS, index=9, key=f"{chave}_opcao")
    inicio = fim = ""
    if sempre_datas or escolha == "Período personalizado":
        a, b = st.columns(2)
        inicio = campo_data(a, "Data inicial", f"{chave}_inicio")
        fim = campo_data(b, "Data final", f"{chave}_fim")
    return escolha, inicio, fim


def campo_data(container, rotulo, chave):
    valor = container.date_input(rotulo, value=None, format="DD/MM/YYYY", key=chave)
    return valor.strftime("%d/%m/%Y") if valor else ""
