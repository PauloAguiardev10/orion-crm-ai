"""Tabelas Orion com marcação HTML e valores escapados."""

from html import escape

import streamlit as st


def celula_orion(coluna, valor):
    texto = escape(str(valor if valor is not None else "—"))
    if coluna == "Pontuação" and valor is not None:
        largura = max(0, min(100, int(valor)))
        return f'<span class="orion-score"><span>{texto}</span><progress value="{largura}" max="100" aria-label="Pontuação"></progress></span>'
    if coluna == "Temperatura":
        cor = {"quente": "quente", "morna": "morna", "fria": "fria"}.get(str(valor).casefold(), "neutra")
        return f'<span class="orion-temperatura {cor}">{texto}</span>'
    if coluna == "Motivo do bloqueio":
        return f'<span class="orion-bloqueio">{texto}</span>'
    return texto


def tabela_orion(rotulo, linhas, *, colunas=None):
    colunas = tuple(colunas if colunas is not None else linhas[0])
    cabecalho = "".join(f'<th scope="col">{escape(c)}</th>' for c in colunas)
    corpo = []
    for linha in linhas:
        celulas = "".join(f"<td>{celula_orion(c, linha.get(c))}</td>" for c in colunas)
        corpo.append(f"<tr>{celulas}</tr>")
    nome = escape(rotulo, quote=True)
    st.html(f'<div class="orion-tabela" role="region" aria-label="{nome}" tabindex="0">'
            f'<table aria-label="{nome}"><thead><tr>{cabecalho}</tr></thead><tbody>{"".join(corpo)}</tbody></table></div>')
