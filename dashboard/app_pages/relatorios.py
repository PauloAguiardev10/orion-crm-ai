import os
from pathlib import Path

import streamlit as st

from app_pages.followup_analise import render_analise
from app_pages.relatorios_comerciais import render_relatorio_comercial
from services.followup_configuracoes_service import carregar_configuracoes_followup
from services.relatorios_comerciais_service import CATEGORIAS


def _followup(acesso, laboratorio):
    dados = carregar_configuracoes_followup(**acesso)
    render_analise(dados["configuracao"], acesso, laboratorio)


def render_relatorios():
    nivel = st.session_state.get("nivel")
    if nivel not in {"orion_admin", "parceiro_admin", "admin_empresa"}:
        st.error("Acesso restrito.")
        return
    empresa = st.session_state.get("empresa_ativa_id", st.session_state.get("empresa_id"))
    empresa_login = st.session_state.get("empresa_login_id")
    if not empresa or not empresa_login:
        st.info("Selecione uma empresa para consultar seus relatórios.")
        return
    acesso = dict(empresa_id=empresa, empresa_login_id=empresa_login, nivel=nivel)
    laboratorio = os.getenv("ORION_FOLLOWUP_LAB") == "1"
    st.html(Path(__file__).resolve().parents[1] / "styles/followup.css")
    with st.container(key="relatorios_painel"):
        if laboratorio:
            st.info("Laboratório local · Os disparos exibidos neste ambiente são simulados.")
        modulo = st.selectbox("Categoria do relatório", ("Follow-up", *CATEGORIAS), key="orion_analytics_categoria")
        try:
            if modulo == "Follow-up":
                _followup(acesso, laboratorio)
            else:
                render_relatorio_comercial(modulo, acesso, laboratorio)
        except PermissionError:
            st.error("Empresa não autorizada para este usuário.")
