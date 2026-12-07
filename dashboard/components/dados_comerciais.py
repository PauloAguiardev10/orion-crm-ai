"""Formatação de apresentação para tabelas de leitura do CRM."""

from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import streamlit as st

from services.empresa_contexto_service import obter_empresa_por_id


PERFIS = {"orion_admin": "Administração Orion", "parceiro_admin": "Administração do parceiro",
          "admin_empresa": "Administração da empresa", "usuario": "Usuário", "vendedor": "Vendedor"}


def texto_comercial(valor, padrao="—"):
    if pd.isna(valor) or isinstance(valor, str) and valor.strip().casefold() in {"", "none", "nan", "n/a", "empty"}:
        return padrao
    return valor


def rotulos_cadastro(opcoes):
    ocorrencias = Counter(opcoes.values())
    return {chave: rotulo if ocorrencias[rotulo] == 1 else f"{rotulo} · ref. {chave}"
            for chave, rotulo in opcoes.items()}


def _data_local(valor, fuso, com_hora):
    if pd.isna(valor):
        return "—"
    if isinstance(valor, date) and not isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y")
    instante = pd.to_datetime(valor, errors="coerce", utc=True)
    if pd.isna(instante):
        return "—"
    if not com_hora:
        return instante.strftime("%d/%m/%Y")
    return instante.tz_convert(fuso).strftime("%d/%m/%Y %H:%M")


def tabela_comercial(dados, rotulos, *, datas=(), horarios=()):
    por_rotulo = {}
    for campo, rotulo in rotulos.items():
        if campo in dados.columns:
            por_rotulo.setdefault(rotulo, campo)
    campos = list(por_rotulo.values())
    exibicao = dados.loc[:, campos].copy()
    fuso = "America/Fortaleza"
    if horarios and (empresa_id := st.session_state.get("empresa_ativa_id", st.session_state.get("empresa_id"))):
        empresa = obter_empresa_por_id(empresa_id)
        try:
            fuso = ZoneInfo(empresa["timezone"]).key if empresa else fuso
        except ZoneInfoNotFoundError:
            pass

    for campo in campos:
        if campo in datas or campo in horarios:
            exibicao[campo] = exibicao[campo].map(lambda valor: _data_local(valor, fuso, campo in horarios))
        elif pd.api.types.is_bool_dtype(exibicao[campo]):
            exibicao[campo] = exibicao[campo].map({True: "Sim", False: "Não"}).fillna("—")
        elif not pd.api.types.is_numeric_dtype(exibicao[campo]) or exibicao[campo].isna().any():
            exibicao[campo] = exibicao[campo].map(lambda valor: str(texto_comercial(valor)))
    st.dataframe(exibicao.rename(columns=rotulos), width="stretch", hide_index=True)
