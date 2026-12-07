from html import escape
from pathlib import Path
import re
import unicodedata

import pandas as pd
import streamlit as st

from components.dados_comerciais import texto_comercial
from services.leads_service import STATUS_LISTA


TAMANHO_PAGINA = 8
CORES_ETAPAS = ("#22d3ee", "#6366f1", "#22d3ee", "#6366f1", "#d946ef", "#22c55e", "#ef4444")
CAMPOS_FILTRO = {
    "responsavel": "Responsável",
    "temperatura": "Temperatura",
    "produto": "Serviço de interesse",
    "canal": "Canal",
}
PADROES = {
    "nome": "Lead sem nome",
    "telefone": "",
    "produto": "Não identificado",
    "temperatura": "fria",
    "score": 0,
    "responsavel": "Não atribuído",
    "canal": "WhatsApp",
    "status": "Aguardando atendimento",
    "criado_em": None,
}
CANAIS = {"Facebook": "Facebook Messenger", "Messenger": "Facebook Messenger", "Instagram": "Instagram Direct"}


def normalizar_texto(valor):
    return "".join(
        caractere for caractere in unicodedata.normalize("NFKD", valor.strip().casefold())
        if not unicodedata.combining(caractere)
    )


def preparar_leads(leads, empresa_id):
    # A consulta já filtra pela empresa. O quadro também valida o escopo recebido.
    dados = leads.loc[leads["empresa_id"].eq(empresa_id)].copy()
    for campo, padrao in PADROES.items():
        if campo not in dados:
            dados[campo] = padrao
        elif padrao is not None:
            dados[campo] = dados[campo].fillna(padrao)
    dados["canal"] = dados["canal"].replace(CANAIS)
    dados["data_entrada"] = pd.to_datetime(dados["criado_em"], errors="coerce", utc=True)
    return dados


def filtrar_leads(dados, filtros):
    mascara = pd.Series(True, index=dados.index)
    busca = normalizar_texto(filtros.get("busca", ""))
    if busca:
        nomes = dados["nome"].map(normalizar_texto)
        encontrados = nomes.str.contains(busca, regex=False)
        if re.fullmatch(r"[0-9+().\s-]+", busca) and (digitos := re.sub(r"\D", "", busca)):
            telefones = dados["telefone"].astype(str).str.replace(r"\D", "", regex=True)
            encontrados |= telefones.str.contains(digitos, regex=False)
        mascara &= encontrados

    for campo in CAMPOS_FILTRO:
        if (valor := filtros.get(campo)) is not None:
            mascara &= dados[campo].eq(valor)

    if periodo := filtros.get("periodo"):
        inicio = pd.Timestamp(periodo[0], tz="UTC")
        fim = pd.Timestamp(periodo[-1], tz="UTC") + pd.Timedelta(days=1)
        mascara &= dados["data_entrada"].ge(inicio) & dados["data_entrada"].lt(fim)

    return dados.loc[mascara]


def render_filtros(dados, estado, chave):
    def limpar():
        estado["filtros"] = {}
        estado["paginas"].clear()
        estado["formulario"] += 1

    filtros = estado["filtros"]
    with st.form(f"{chave}_filtros_{estado['formulario']}", border=False):
        busca, responsavel, temperatura = st.columns([2, 1, 1])
        produto, canal, periodo = st.columns([2, 1, 1])
        with busca:
            valores = {"busca": st.text_input("Nome ou telefone", value=filtros.get("busca", ""), placeholder="Buscar lead")}
        for coluna, campo in zip((responsavel, temperatura, produto, canal), CAMPOS_FILTRO):
            with coluna:
                opcoes = sorted(dados[campo].unique().tolist(), key=lambda item: str(item).casefold())
                selecionado = filtros.get(campo)
                valores[campo] = st.selectbox(
                    CAMPOS_FILTRO[campo], opcoes,
                    index=opcoes.index(selecionado) if selecionado in opcoes else None,
                    placeholder="Todos",
                    format_func=str.capitalize if campo == "temperatura" else str,
                )
        with periodo:
            # Datas de entrada seguem a data UTC armazenada pelo CRM.
            valores["periodo"] = st.date_input("Período de entrada", value=filtros.get("periodo", ()), format="DD/MM/YYYY")
        aplicar, limpar_filtros, _ = st.columns([1, 1, 3])
        with aplicar:
            aplicou = st.form_submit_button("Aplicar filtros", type="primary")
        with limpar_filtros:
            st.form_submit_button("Limpar filtros", on_click=limpar)

    if aplicou:
        estado["filtros"] = valores
        estado["paginas"].clear()


def render_card(lead, detalhe, chave):
    def campo(nome):
        return escape(str(texto_comercial(lead[nome])))

    temperatura = str(texto_comercial(lead["temperatura"], "fria")).capitalize()
    tom = {"Quente": "quente", "Morna": "morna", "Fria": "fria"}.get(temperatura, "neutra")
    data = lead["data_entrada"].strftime("%d/%m/%Y") if pd.notna(lead["data_entrada"]) else "—"
    nome = campo("nome")

    with st.container(key=f"orion_funil_card_{chave}"):
        st.html(f"""
            <div class="orion-funil-card-conteudo">
              <h3 title="{nome}">{nome}</h3>
              <p class="orion-funil-servico" title="{campo('produto')}">{campo('produto')}</p>
              <div class="orion-funil-indicadores">
                <span class="orion-funil-temperatura {tom}">{escape(temperatura)}</span>
                <span class="orion-funil-pontuacao">Pontuação <strong>{campo('score')}</strong></span>
              </div>
              <dl>
                <div><dt>Responsável</dt><dd title="{campo('responsavel')}">{campo('responsavel')}</dd></div>
                <div><dt>Canal</dt><dd title="{campo('canal')}">{campo('canal')}</dd></div>
                <div><dt>Entrada</dt><dd>{data}</dd></div>
              </dl>
            </div>
        """)
        st.button("Ver lead", icon=":material/arrow_forward:", key=f"funil_ver_{chave}",
                  on_click=detalhe, args=(int(lead["id"]),), help=f"Abrir detalhes de {lead['nome']}")


def render_funil(leads, empresa_id, abrir_detalhe):
    chave = f"funil_{empresa_id}"
    estado = st.session_state.setdefault(chave, {"filtros": {}, "paginas": {}, "formulario": 0})
    dados = preparar_leads(leads, empresa_id)
    st.html(Path(__file__).parent.parent / "styles" / "funil.css")
    painel = st.container(key="orion_funil")
    with painel, st.container(key="orion_funil_filtros"):
        with st.expander("Filtros", expanded=True, key=f"{chave}_painel_filtros"):
            render_filtros(dados, estado, chave)
    filtradas = filtrar_leads(dados, estado["filtros"])
    etapas = filtradas["status"].map(normalizar_texto).replace({"em qualifica??o": "em qualificacao"})
    conhecidos = {normalizar_texto(status) for status in STATUS_LISTA}
    sem_etapa = int((~etapas.isin(conhecidos)).sum())

    with painel:
        st.html("""
            <div class="orion-funil-navegacao" role="group" aria-label="Navegação entre etapas">
              <button type="button" data-direcao="-1" aria-label="Etapa anterior" title="Etapa anterior" disabled>
                <span aria-hidden="true">&#x2039;</span>
              </button>
              <button type="button" data-direcao="1" aria-label="Próxima etapa" title="Próxima etapa">
                <span aria-hidden="true">&#x203A;</span>
              </button>
            </div>
        """)
    with painel, st.container(key="orion_funil_quadro"):
        for indice, (coluna, status, cor) in enumerate(zip(st.columns(len(STATUS_LISTA)), STATUS_LISTA, CORES_ETAPAS)):
            with coluna, st.container(key=f"orion_funil_etapa_{indice}"):
                etapa = filtradas.loc[etapas.eq(normalizar_texto(status))]
                total = len(etapa)
                paginas = max(1, (total + TAMANHO_PAGINA - 1) // TAMANHO_PAGINA)
                pagina = min(estado["paginas"].get(indice, 0), paginas - 1)
                inicio = pagina * TAMANHO_PAGINA
                total_formatado = f"{total:,}".replace(",", ".")
                st.html(f"""
                    <div class="orion-funil-cabecalho" style="--etapa: {cor}">
                      <h2 class="notranslate" lang="pt-BR" translate="no">{escape(status)}</h2>
                      <span class="orion-funil-total" aria-label="{total} leads">{total_formatado}</span>
                    </div>
                """)
                with st.container(key=f"orion_funil_lista_{indice}_{pagina}"):
                    if not total:
                        st.html('<p class="orion-funil-vazio">Nenhuma lead nesta etapa</p>')
                    for _, lead in etapa.iloc[inicio:inicio + TAMANHO_PAGINA].iterrows():
                        render_card(lead, abrir_detalhe, f"{chave}_{indice}_{lead['id']}")
                with st.container(key=f"orion_funil_rodape_{indice}"):
                    anterior, faixa, proximo = st.columns([1, 1, 1], vertical_alignment="center")
                    with anterior:
                        st.button("Anterior", icon=":material/chevron_left:", type="tertiary",
                                  key=f"{chave}_anterior_{indice}", disabled=pagina == 0,
                                  on_click=estado["paginas"].__setitem__, args=(indice, pagina - 1))
                    with faixa:
                        intervalo = f"{inicio + 1}–{min(inicio + TAMANHO_PAGINA, total)} de {total}" if total else "—"
                        st.html(f'<p class="orion-funil-faixa">{intervalo}</p>')
                    with proximo:
                        st.button("Próxima", icon=":material/chevron_right:", type="tertiary",
                                  key=f"{chave}_proximo_{indice}", disabled=pagina == paginas - 1,
                                  on_click=estado["paginas"].__setitem__, args=(indice, pagina + 1))
    painel.html("""
        <script>(() => {
        const painelFunil = document.querySelector(".st-key-orion_funil");
        const quadroFunil = painelFunil?.querySelector(".st-key-orion_funil_quadro");
        const setasFunil = painelFunil?.querySelector(".orion-funil-navegacao");
        if (quadroFunil && setasFunil && !setasFunil.dataset.configuradas) {
            setasFunil.dataset.configuradas = "true";
            const anterior = setasFunil.querySelector('[data-direcao="-1"]');
            const proxima = setasFunil.querySelector('[data-direcao="1"]');
            const atualizar = () => {
                anterior.disabled = quadroFunil.scrollLeft <= 1;
                proxima.disabled = quadroFunil.scrollLeft + quadroFunil.clientWidth >= quadroFunil.scrollWidth - 1;
            };
            const navegar = (direcao) => {
                const faixa = quadroFunil.querySelector('[data-testid="stHorizontalBlock"]');
                if (!faixa) return;
                const esquerda = quadroFunil.getBoundingClientRect().left;
                const posicoes = Array.from(faixa.children, coluna => coluna.getBoundingClientRect().left - esquerda);
                const deslocamento = direcao > 0
                    ? posicoes.find(posicao => posicao > 1)
                    : posicoes.findLast(posicao => posicao < -1);
                if (deslocamento !== undefined) {
                    quadroFunil.scrollBy({left: deslocamento, behavior: "instant"});
                }
                atualizar();
            };
            quadroFunil.tabIndex = 0;
            quadroFunil.setAttribute("role", "region");
            quadroFunil.setAttribute("aria-label", "Etapas do Funil Comercial");
            anterior.addEventListener("click", () => navegar(-1));
            proxima.addEventListener("click", () => navegar(1));
            quadroFunil.addEventListener("scroll", atualizar, {passive: true});
            const tamanho = new ResizeObserver(() => {
                if (!quadroFunil.isConnected) tamanho.disconnect();
                else atualizar();
            });
            tamanho.observe(quadroFunil);
            atualizar();
        }
        })();</script>
    """, unsafe_allow_javascript=True)
    if sem_etapa:
        painel.caption(f"{sem_etapa} lead(s) com status fora das etapas do funil.")
