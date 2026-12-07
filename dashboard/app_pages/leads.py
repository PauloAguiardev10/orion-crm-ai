import streamlit as st
from html import escape

from components.dados_comerciais import texto_comercial

from services.leads_service import (
    atualizar_lead,
    carregar_responsaveis_leads,
    STATUS_LISTA
)


MOTIVOS_PERDA = [
    "Sem orçamento",
    "Sem interesse",
    "Fechou com concorrente",
    "Não respondeu",
    "Momento errado",
    "Outro motivo"
]


def valor_seguro(lead, coluna, padrao="Não informado"):
    try:
        return texto_comercial(lead[coluna], padrao)
    except Exception:
        return padrao


def normalizar_status(status):
    status = str(status).strip().lower()

    if "aguardando resposta" in status:
        return "Aguardando resposta"

    if "em qualifica??o" in status or "em qualificacao" in status:
        return "Em qualificação"

    if "aguardando" in status:
        return "Aguardando atendimento"

    if status == "em" or "em atendimento" in status:
        return "Em atendimento"

    if "proposta" in status:
        return "Proposta enviada"

    if "não fechado" in status or "nao fechado" in status:
        return "Não fechado"

    if "fechado" in status:
        return "Negócio fechado"

    return "Aguardando atendimento"


def render_leads(leads):

    st.title("📋 Leads")

    leads = leads.copy()

    colunas_padrao = {
        "nome": "Lead sem nome",
        "empresa": "Empresa não informada",
        "telefone": "Não informado",
        "canal": None,
        "origem": "Não informado",
        "produto": "Não identificado",
        "temperatura": "fria",
        "score": 0,
        "status": "Aguardando atendimento",
        "responsavel": "Não atribuído",
        "resumo_vendedor": "",
        "historico": "",
        "valor_negocio": 0,
        "mensalidade": 0,
        "motivo_perda": "",
        "observacao_comercial": "",
    }

    for coluna, padrao in colunas_padrao.items():
        if coluna not in leads.columns:
            leads[coluna] = padrao

    if "canal" not in leads.columns or leads["canal"].isna().all():
        leads["canal"] = leads["origem"]

    leads["status"] = leads["status"].apply(normalizar_status)

    leads["status_normalizado"] = (
        leads["status"]
        .fillna("Aguardando atendimento")
        .astype(str)
        .str.strip()
        .str.lower()
    )

    empresa_id = st.session_state.empresa_id
    opcoes_responsavel = [(None, "Não atribuído"), *carregar_responsaveis_leads(empresa_id)]
    responsaveis = list(dict.fromkeys(nome for _, nome in opcoes_responsavel))

    st.markdown("## 🔎 Filtros")

    f1, f2, f3, f4 = st.columns(4)

    with f1:
        filtro_status = st.selectbox(
            "Status",
            ["Todos"] + STATUS_LISTA
        )

    with f2:
        temperaturas_opcoes = [
            "Todas",
            "Quentes",
            "Mornas",
            "Frias",
        ]

        filtro_temperatura = st.selectbox(
            "Temperatura",
            temperaturas_opcoes,
            key="leads_filtro_temperatura",
        )

    with f3:
        canais = sorted(
            leads["canal"]
            .fillna("Não informado")
            .astype(str)
            .unique()
            .tolist()
        )

        filtro_canal = st.selectbox(
            "Canal",
            ["Todos"] + canais
        )

    with f4:
        filtro_responsavel = st.selectbox(
            "Responsável",
            ["Todos"] + responsaveis
        )

    busca = st.text_input("Buscar nome/empresa/produto")

    leads_filtradas = leads.copy()

    if filtro_status != "Todos":
        filtro_status_normalizado = filtro_status.strip().lower()

        leads_filtradas = leads_filtradas[
            leads_filtradas["status_normalizado"].str.contains(
                filtro_status_normalizado,
                na=False
            )
        ]

    if filtro_temperatura != "Todas":
        mapa_temperaturas = {
            "Quentes": "quente",
            "Mornas": "morna",
            "Frias": "fria",
        }

        temperatura_selecionada = mapa_temperaturas[filtro_temperatura]

        leads_filtradas = leads_filtradas[
            leads_filtradas["temperatura"]
            .fillna("")
            .astype(str)
            .str.strip()
            .str.lower()
            == temperatura_selecionada
        ]

    if filtro_canal != "Todos":
        leads_filtradas = leads_filtradas[
            leads_filtradas["canal"].astype(str) == filtro_canal
        ]

    if filtro_responsavel != "Todos":
        leads_filtradas = leads_filtradas[
            leads_filtradas["responsavel"].astype(str) == filtro_responsavel
        ]

    if busca:
        busca = busca.lower()

        leads_filtradas = leads_filtradas[
            leads_filtradas["nome"].fillna("").astype(str).str.lower().str.contains(busca, na=False)
            |
            leads_filtradas["empresa"].fillna("").astype(str).str.lower().str.contains(busca, na=False)
            |
            leads_filtradas["produto"].fillna("").astype(str).str.lower().str.contains(busca, na=False)
        ]

    st.markdown("---")

    st.markdown(
        """
        <style>
        .leads-context-card {
            background:
                radial-gradient(circle at 0% 0%, rgba(34,211,238,.09), transparent 38%),
                linear-gradient(145deg, rgba(15,23,42,.97), rgba(3,8,20,.96));
            border: 1px solid rgba(34,211,238,.24);
            border-radius: 18px;
            padding: 16px 18px;
            margin: 8px 0 18px 0;
            box-shadow: 0 0 26px rgba(34,211,238,.065);
        }

        .leads-context-title {
            color: #FFFFFF;
            font-size: 15px;
            font-weight: 800;
            margin-bottom: 4px;
        }

        .leads-context-subtitle {
            color: #94A3B8;
            font-size: 13px;
        }

        .leads-empty-card {
            background:
                radial-gradient(circle at 50% 0%, rgba(99,102,241,.09), transparent 44%),
                linear-gradient(145deg, rgba(15,23,42,.96), rgba(3,8,20,.95));
            border: 1px dashed rgba(99,102,241,.40);
            border-radius: 18px;
            padding: 28px 20px;
            margin: 12px 0 18px 0;
            text-align: center;
            color: #CBD5E1;
            box-shadow: 0 0 24px rgba(99,102,241,.06);
        }

        .leads-empty-card strong {
            color: #FFFFFF;
        }

        .lead-card {
            position: relative;
            overflow: hidden;
            background:
                radial-gradient(circle at 0% 0%, rgba(34,211,238,.08), transparent 40%),
                radial-gradient(circle at 100% 100%, rgba(168,85,247,.055), transparent 38%),
                linear-gradient(145deg, rgba(15,23,42,.98), rgba(3,8,20,.96));
            border: 1px solid rgba(34,211,238,.27);
            border-radius: 18px;
            padding: 20px 20px 20px 22px;
            margin-bottom: 16px;
            box-shadow:
                0 0 28px rgba(34,211,238,.07),
                0 12px 28px rgba(0,0,0,.16);
            transition: transform .18s ease, border-color .18s ease, box-shadow .18s ease;
        }

        .lead-card::before {
            content: "";
            position: absolute;
            left: 0;
            top: 14px;
            bottom: 14px;
            width: 3px;
            border-radius: 999px;
            background: linear-gradient(180deg, #67E8F9, #22D3EE, #6366F1);
            box-shadow: 0 0 12px rgba(34,211,238,.78);
        }

        .lead-card:hover {
            transform: translateY(-2px);
            border-color: rgba(34,211,238,.48);
            box-shadow:
                0 0 36px rgba(34,211,238,.12),
                0 14px 32px rgba(0,0,0,.20);
        }

        .lead-title {
            color: #FFFFFF;
            font-size: 22px;
            font-weight: 850;
            margin-bottom: 10px;
            letter-spacing: -0.015em;
            text-shadow: 0 0 18px rgba(34,211,238,.08);
        }

        .lead-line {
            color: #CBD5E1;
            font-size: 14px;
            margin-bottom: 6px;
        }

        [data-testid="stSelectbox"] > div > div,
        [data-testid="stTextInput"] > div > div,
        [data-testid="stNumberInput"] > div > div,
        [data-testid="stTextArea"] textarea {
            border-radius: 12px !important;
        }

        [data-testid="stSelectbox"] > div > div:focus-within,
        [data-testid="stTextInput"] > div > div:focus-within,
        [data-testid="stNumberInput"] > div > div:focus-within,
        [data-testid="stTextArea"] textarea:focus {
            border-color: rgba(34,211,238,.68) !important;
            box-shadow:
                0 0 0 1px rgba(34,211,238,.15),
                0 0 18px rgba(34,211,238,.09) !important;
        }

        [data-testid="stExpander"] {
            border-color: rgba(34,211,238,.20) !important;
            box-shadow: 0 0 22px rgba(34,211,238,.045);
        }

        div[data-testid="stButton"] > button {
            border-radius: 12px !important;
            transition: transform .18s ease, border-color .18s ease, box-shadow .18s ease;
        }

        div[data-testid="stButton"] > button:hover {
            transform: translateY(-1px);
            border-color: rgba(34,211,238,.62) !important;
            box-shadow: 0 0 18px rgba(34,211,238,.12) !important;
        }
        </style>
        """,
        unsafe_allow_html=True
    )

    st.markdown(
        """
        <div class="leads-context-card">
            <div class="leads-context-title">Gestão comercial de leads</div>
            <div class="leads-context-subtitle">
                Filtre oportunidades, acompanhe score e temperatura e atualize o andamento comercial.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if leads_filtradas.empty:
        mensagem_vazia = (
            "Nenhuma lead registrada ainda."
            if leads.empty
            else "Nenhuma lead encontrada com os filtros selecionados."
        )

        st.markdown(
            f"""
            <div class="leads-empty-card">
                <strong>{mensagem_vazia}</strong><br>
                A estrutura da gestão permanece disponível e será preenchida automaticamente quando houver oportunidades.
            </div>
            """,
            unsafe_allow_html=True,
        )
        return


    for _, lead in leads_filtradas.iterrows():

        lead_id = valor_seguro(lead, "id", "0")
        nome = valor_seguro(lead, "nome", "Lead sem nome")
        empresa = valor_seguro(lead, "empresa", "Empresa não informada")
        telefone = valor_seguro(lead, "telefone", "Não informado")
        canal = valor_seguro(lead, "canal", "Não informado")
        produto = valor_seguro(lead, "produto", "Não identificado")
        temperatura = valor_seguro(lead, "temperatura", "fria")
        score = valor_seguro(lead, "score", 0)

        status_atual = normalizar_status(
            valor_seguro(
                lead,
                "status",
                "Aguardando atendimento"
            )
        )

        responsavel_atual = valor_seguro(
            lead,
            "responsavel",
            "Não atribuído"
        )

        valor_atual = valor_seguro(
            lead,
            "valor_negocio",
            0
        )

        mensalidade_atual = valor_seguro(
            lead,
            "mensalidade",
            0
        )

        motivo_perda_atual = valor_seguro(
            lead,
            "motivo_perda",
            ""
        )

        observacao_atual = valor_seguro(
            lead,
            "observacao_comercial",
            ""
        )

        st.markdown(
            f"""
            <div class="lead-card">
                <div class="lead-title">{escape(str(nome))}</div>
                <div class="lead-line">🏢 {escape(str(empresa))}</div>
                <div class="lead-line">📲 {escape(str(telefone))}</div>
                <div class="lead-line">📡 {escape(str(canal))}</div>
                <div class="lead-line">🧩 {escape(str(produto))}</div>
                <div class="lead-line">🔥 {escape(str(temperatura))} • Pontuação {escape(str(score))}</div>
                <div class="lead-line">📌 {escape(str(status_atual))}</div>
                <div class="lead-line">👨‍💼 {escape(str(responsavel_atual))}</div>
            </div>
            """,
            unsafe_allow_html=True
        )

        c1, c2 = st.columns(2)

        with c1:
            novo_status = st.selectbox(
                "Situação comercial",
                STATUS_LISTA,
                index=STATUS_LISTA.index(status_atual)
                if status_atual in STATUS_LISTA
                else 0,
                key=f"status_{lead_id}"
            )

        with c2:
            especialista_atual = valor_seguro(lead, "especialista_id", None)
            especialista_atual = int(especialista_atual) if especialista_atual is not None else None
            vinculo_atual = next(
                (item for item in opcoes_responsavel if item[0] == especialista_atual and especialista_atual is not None),
                (especialista_atual, responsavel_atual),
            )
            opcoes_lead = opcoes_responsavel if vinculo_atual in opcoes_responsavel else [*opcoes_responsavel, vinculo_atual]
            nomes_opcoes = [nome for _, nome in opcoes_lead]
            especialista_id, responsavel = st.selectbox(
                "Responsável",
                opcoes_lead,
                index=opcoes_lead.index(vinculo_atual),
                format_func=lambda item: (
                    f"{item[1]} (#{item[0]})" if nomes_opcoes.count(item[1]) > 1 else item[1]
                ),
                key=f"responsavel_{lead_id}"
            )

        valor_negocio = float(valor_atual or 0)
        mensalidade = float(mensalidade_atual or 0)
        motivo_perda = str(motivo_perda_atual or "")
        observacao_comercial = str(observacao_atual or "")

        if novo_status == "Negócio fechado":

            st.markdown("### 💰 Dados do negócio fechado")

            n1, n2 = st.columns(2)

            with n1:
                valor_negocio = st.number_input(
                    "Valor do contrato",
                    min_value=0.0,
                    value=float(valor_atual or 0),
                    step=100.0,
                    key=f"valor_negocio_{lead_id}"
                )

            with n2:
                mensalidade = st.number_input(
                    "Mensalidade",
                    min_value=0.0,
                    value=float(mensalidade_atual or 0),
                    step=100.0,
                    key=f"mensalidade_{lead_id}"
                )

            motivo_perda = ""

        elif novo_status == "Não fechado":

            st.markdown("### ❌ Motivo da perda")

            index_motivo = (
                MOTIVOS_PERDA.index(motivo_perda_atual)
                if motivo_perda_atual in MOTIVOS_PERDA
                else 0
            )

            motivo_perda = st.selectbox(
                "Motivo da perda",
                MOTIVOS_PERDA,
                index=index_motivo,
                key=f"motivo_perda_{lead_id}"
            )

            observacao_comercial = st.text_area(
                "Observação comercial",
                value=str(observacao_atual or ""),
                key=f"observacao_comercial_{lead_id}"
            )

            valor_negocio = 0
            mensalidade = 0

        else:
            motivo_perda = ""
            valor_negocio = float(valor_atual or 0)
            mensalidade = float(mensalidade_atual or 0)
            observacao_comercial = str(observacao_atual or "")

        if st.session_state.get("nivel") in {"orion_admin", "parceiro_admin", "admin_empresa"}:
            from app_pages.followup_manual import abrir_followup_manual

            st.button(
                "Iniciar Follow-up", key=f"followup_lead_{lead_id}",
                on_click=abrir_followup_manual, args=(lead_id,),
            )

        if st.button(
            "Salvar lead",
            key=f"salvar_{lead_id}"
        ):
            atualizada = atualizar_lead(
                lead_id,
                normalizar_status(novo_status),
                responsavel,
                valor_negocio,
                mensalidade,
                motivo_perda,
                observacao_comercial,
                empresa_id=empresa_id,
                especialista_id=especialista_id,
                preservar_responsavel=(especialista_id, responsavel) == vinculo_atual,
            )
            if atualizada:
                st.success("Lead atualizada com sucesso.")
                st.rerun()
            else:
                st.error("A lead ou o responsável não está disponível para esta empresa.")

        resumo = valor_seguro(lead, "resumo_vendedor", "")

        with st.expander("🧠 Resumo Comercial"):
            if resumo:
                st.text(resumo)
            else:
                st.info("Resumo não disponível.")

        historico = valor_seguro(lead, "historico", "")

        if historico:
            with st.expander("💬 Conversa da Sofia"):
                st.text(historico)

        st.markdown("<br>", unsafe_allow_html=True)
