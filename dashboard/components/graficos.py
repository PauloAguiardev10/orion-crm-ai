from datetime import datetime

import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


NEON_COLORS = [
    "#00E5FF",
    "#7C3AED",
    "#2563EB",
    "#06B6D4",
    "#9333EA",
    "#22C55E",
    "#F97316"
]


def grafico_donut(df, coluna, titulo):

    if df is None or df.empty:
        st.info("Sem dados para gerar gráfico.")
        return

    if coluna not in df.columns:
        st.warning(f"Coluna '{coluna}' não encontrada.")
        return

    dados = (
        df[coluna]
        .fillna("Não informado")
        .astype(str)
        .replace("", "Não informado")
        .value_counts()
        .reset_index()
    )

    if dados.empty:
        st.info("Sem dados suficientes para gráfico.")
        return

    dados.columns = [
        "Categoria",
        "Quantidade"
    ]

    fig = px.pie(
        dados,
        names="Categoria",
        values="Quantidade",
        hole=0.68,
        title=titulo,
        color_discrete_sequence=NEON_COLORS
    )

    fig.update_traces(
        textposition="inside",
        textinfo="percent+label",
        marker=dict(
            line=dict(
                color="#020617",
                width=2
            )
        ),
        pull=[0.04 for _ in range(len(dados))]
    )

    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",

        font=dict(
            color="white",
            size=14
        ),

        title_font=dict(
            size=20,
            color="#E0F2FE"
        ),

        legend=dict(
            orientation="h",
            y=-0.20,
            x=0.5,
            xanchor="center",
            font=dict(
                size=12,
                color="white"
            )
        ),

        margin=dict(
            t=60,
            b=70,
            l=20,
            r=20
        ),

        height=420
    )

    st.plotly_chart(
        fig,
        use_container_width=True
    )

def grafico_evolucao(principal, comparado, rotulos):
    figura = go.Figure()
    for nome, serie, traco in (("Analisado", principal, "solid"), ("Comparado", comparado, "dash")):
        for i, cor in ((1, "#38bdf8"), (2, "#818cf8")):
            if len(serie) == 1:
                figura.add_bar(x=[datetime.strptime(serie[0][0], "%d/%m/%Y")], y=[serie[0][i]],
                               name=f"{rotulos[i]} · {nome}", marker_color=cor, text=[serie[0][i]],
                               textposition="outside", width=43_200_000)
            elif serie:
                figura.add_scatter(x=[datetime.strptime(r[0], "%d/%m/%Y") for r in serie], y=[r[i] for r in serie],
                                    name=f"{rotulos[i]} · {nome}", mode="lines+markers",
                                    line={"color": cor, "dash": traco}, hovertemplate="%{x|%d/%m/%Y} · %{y}<extra></extra>")
    figura.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#111c33", height=320, barmode="group",
                         margin={"l": 12, "r": 12, "t": 20, "b": 10}, xaxis_tickformat="%d/%m/%Y",
                         yaxis={"rangemode": "tozero", "tickformat": "d"}, legend={"orientation": "h", "y": -.22})
    st.plotly_chart(figura, width="stretch", config={"displayModeBar": False})


def grafico_distribuicao(titulo, principal, comparado, unidade):
    atual = {nome: total for nome, total, _ in principal}
    anterior = {nome: total for nome, total, _ in comparado}
    ordem = sorted(atual.keys() | anterior.keys(), key=lambda nome: (-atual.get(nome, 0), -anterior.get(nome, 0), nome))
    destaques = ordem[:10][::-1]
    if not destaques:
        return
    figura = go.Figure()
    figura.add_bar(name="Período analisado", x=[atual.get(nome, 0) for nome in destaques], y=destaques,
                   orientation="h", marker_color="#38bdf8")
    if anterior:
        figura.add_bar(name="Período comparado", x=[anterior.get(nome, 0) for nome in destaques], y=destaques,
                       orientation="h", marker_color="#818cf8")
    figura.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#111c33",
                         title=titulo, barmode="group", height=160 + 34 * len(destaques),
                         xaxis_title=unidade, xaxis_tickformat="d", legend={"orientation": "h", "y": -.2})
    st.plotly_chart(figura, width="stretch", config={"displayModeBar": False})
    if len(ordem) > len(destaques):
        st.caption("Gráfico com até 10 grupos. A tabela e os relatórios incluem todos os grupos.")
