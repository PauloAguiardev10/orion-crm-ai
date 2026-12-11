
import os
from pathlib import Path

import requests
import streamlit as st

from database.db import conectar
from services.empresa_contexto_service import listar_empresas_permitidas
from styles.theme import estilizar_icones_menu


@st.cache_data(ttl=30, show_spinner=False)
def obter_status_whatsapp():
    origem = os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000").rstrip("/")
    try:
        resposta = requests.get(
            f"{origem}/status/waha",
            timeout=3,
        )
        resposta.raise_for_status()

        dados = resposta.json()

        if not isinstance(dados, dict):
            return {
                "status": "INVALID_RESPONSE",
                "conectado": False,
                "requer_intervencao": False,
            }

        return dados

    except (requests.RequestException, ValueError):
        return {
            "status": "UNAVAILABLE",
            "conectado": False,
            "requer_intervencao": False,
        }


def resolver_caminho_logo(logo_path):
    """
    Resolve caminhos de imagens sempre a partir da pasta
    dashboard, independentemente do diretorio em que o
    Streamlit foi iniciado.
    """

    pasta_dashboard = (
        Path(__file__).resolve().parent.parent
    )

    if not logo_path:
        return None

    caminho = Path(str(logo_path))

    if not caminho.is_absolute():
        caminho = (
            pasta_dashboard
            / caminho
        )

    return str(caminho)


def obter_logo_empresa(empresa_id):
    conn = None

    try:
        conn = conectar()

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT logo_path
                FROM empresas
                WHERE id = %s
                """,
                (int(empresa_id),),
            )

            resultado = cursor.fetchone()

        if resultado and resultado[0]:
            return resolver_caminho_logo(
                resultado[0]
            )

    except Exception:
        pass

    finally:
        if conn:
            conn.close()

    return resolver_caminho_logo(
        "assets/logo_orion.png"
    )


def inicializar_contexto_empresa():
    if "empresa_login_id" not in st.session_state:
        st.session_state.empresa_login_id = st.session_state.get(
            "empresa_id"
        )

    if "empresa_login_nome" not in st.session_state:
        st.session_state.empresa_login_nome = st.session_state.get(
            "empresa"
        )

    if "empresa_ativa_id" not in st.session_state:
        st.session_state.empresa_ativa_id = st.session_state.get(
            "empresa_id"
        )

    if "empresa_ativa_nome" not in st.session_state:
        st.session_state.empresa_ativa_nome = st.session_state.get(
            "empresa"
        )


def aplicar_empresa_ativa(
    empresa_id,
    empresa_nome,
):
    st.session_state.empresa_ativa_id = int(empresa_id)
    st.session_state.empresa_ativa_nome = empresa_nome

    # Mantemos compatibilidade com as telas atuais.
    st.session_state.empresa_id = int(empresa_id)
    st.session_state.empresa = empresa_nome


def render_seletor_empresa():
    """
    Renderiza o seletor de contexto multiempresa.

    IMPORTANTE:
    Esta função não é mais exibida diretamente na sidebar.
    Ela é utilizada na tela Visão Geral.
    """

    nivel = st.session_state.get(
        "nivel",
        "usuario",
    )

    empresa_login_id = st.session_state.get(
        "empresa_login_id"
    )

    if (
        nivel not in [
            "orion_admin",
            "parceiro_admin",
        ]
        or not empresa_login_id
    ):
        return

    empresas = listar_empresas_permitidas(
        nivel,
        int(empresa_login_id),
    )

    if empresas.empty:
        st.info(
            "Nenhuma empresa disponível."
        )
        return

    opcoes = {}

    for _, row in empresas.iterrows():

        empresa_id = int(row["id"])
        nome = str(row["nome"])
        tipo = str(
            row["tipo"]
            or "cliente"
        )

        if empresa_id == int(empresa_login_id):

            label = (
                f"🏢 {nome} — painel principal"
            )

        elif tipo == "cliente":

            label = f"👤 {nome}"

        elif tipo == "parceiro":

            label = f"🤝 {nome}"

        else:

            label = f"🏢 {nome}"

        opcoes[label] = {
            "id": empresa_id,
            "nome": nome,
        }

    labels = list(
        opcoes.keys()
    )

    empresa_ativa_id = int(
        st.session_state.get(
            "empresa_ativa_id",
            empresa_login_id,
        )
    )

    indice = 0

    for i, label in enumerate(labels):

        if (
            int(opcoes[label]["id"])
            == empresa_ativa_id
        ):
            indice = i
            break

    st.markdown(
        "#### 🏢 Empresa ativa"
    )

    selecionada = st.selectbox(
        "Selecionar empresa ativa",
        labels,
        index=indice,
        key="seletor_empresa_ativa",
        label_visibility="collapsed",
    )

    contexto = opcoes[
        selecionada
    ]

    if (
        int(contexto["id"])
        != empresa_ativa_id
    ):
        aplicar_empresa_ativa(
            contexto["id"],
            contexto["nome"],
        )

        st.rerun()

    st.caption(
        "Contexto atual: "
        f"{st.session_state.get('empresa_ativa_nome')}"
    )


CHAVE_MENU = "menu_principal_followup_v2"


def abrir_lead_no_menu(empresa_id, lead_id):
    st.session_state["lead_foco_funil"] = (empresa_id, lead_id)
    st.session_state[CHAVE_MENU] = "📈 Leads"


def voltar_ao_topo_ao_navegar(pagina):
    anterior = st.session_state.get("pagina_anterior")
    st.session_state["pagina_anterior"] = pagina
    if anterior == pagina:
        return
    st.html("""
        <script>
        requestAnimationFrame(() => requestAnimationFrame(() => {
            document.querySelector('[data-testid="stMain"]')?.scrollTo(0, 0);
            window.scrollTo(0, 0);
        }));
        </script>
    """, unsafe_allow_javascript=True)


def render_sidebar():
    inicializar_contexto_empresa()

    nivel = st.session_state.get(
        "nivel",
        "usuario",
    )

    empresa_login_id = (
        st.session_state.get(
            "empresa_login_id"
        )
    )

    empresa_login_nome = (
        st.session_state.get(
            "empresa_login_nome",
            "",
        )
    )

    with st.sidebar:

        st.markdown(
            "<br>",
            unsafe_allow_html=True,
        )

        # =========================================
        # IDENTIDADE VISUAL
        # =========================================
        # A marca exibida pertence à empresa em que
        # o usuário fez login, independentemente do
        # nível de acesso do funcionário.
        # =========================================

        logo_path = obter_logo_empresa(
            empresa_login_id
        )

        nome_marca = (
            str(empresa_login_nome)
            .strip()
            .upper()
        )

        titulo_crm = (
            f"{nome_marca} CRM"
            if nome_marca
            else "ORION SYSTEMS CRM"
        )

        try:

            st.image(
                logo_path,
                width=180,
            )

        except Exception:
            # O título abaixo também identifica a empresa quando a logo não abre.
            pass

        st.markdown(
            f"### {titulo_crm}"
        )

        # =========================================
        # MENU
        # =========================================
        # O seletor de empresa NÃO fica mais aqui.
        # Ele será mostrado dentro da Visão Geral.
        # =========================================

        menu = [
            "🏠 Visão Geral",
            "📈 Leads",
            "💬 Conversas",
            "🎯 Follow-up",
            "🧾 Pedidos",
            "🛒 Produtos",
            "👨‍💼 Especialistas",
            "🔥 Funil Comercial",
            "📊 Serviços e Canais",
            "📌 Resultados",
            "📑 Relatórios",
            "🔌 Integrações",
            "⚙️ Configurações",
        ]

        # Follow-up: acesso restrito aos administradores
        if nivel not in [
            "orion_admin",
            "parceiro_admin",
            "admin_empresa",
        ]:
            if nivel not in {"usuario", "vendedor"}:
                menu.remove("🎯 Follow-up")
            menu.remove("📑 Relatórios")

        # Empresas: acesso Orion e parceiros
        if nivel in [
            "orion_admin",
            "parceiro_admin",
        ]:
            menu.append("🏢 Empresas")

        if st.session_state.get(CHAVE_MENU) not in menu:
            st.session_state[CHAVE_MENU] = menu[0]

        pagina = st.radio(
            "Menu",
            menu,
            key=CHAVE_MENU,
            format_func=lambda opcao: opcao.split(" ", 1)[-1],
            on_change=st.session_state.pop,
            args=("lead_foco_funil", None),
        )
        estilizar_icones_menu(menu)

        st.markdown("---")

        st.success(
            "🟢 Agente IA Online"
        )

        status_whatsapp = obter_status_whatsapp()

        if status_whatsapp.get("conectado"):
            st.success(
                "🟢 WhatsApp Conectado"
            )

        elif status_whatsapp.get(
            "requer_intervencao"
        ):
            st.error(
                "🔴 WhatsApp Desconectado"
            )
            st.caption(
                "Reconexão necessária"
            )

        else:
            st.warning(
                "🟡 WhatsApp Indisponível"
            )

        st.caption(
            "WhatsApp • Instagram Direct • Facebook Messenger"
        )

        st.markdown("---")

        try:

            st.image(
                resolver_caminho_logo(
                    "assets/logo_orion.png"
                ),
                width=130,
            )

        except Exception:

            st.markdown(
                "**ORION SYSTEMS**"
            )

        st.caption(
            "Powered by Orion Systems"
        )

        return pagina
