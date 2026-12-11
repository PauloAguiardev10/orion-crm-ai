import os
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from html import escape

import streamlit as st

from app_pages.followup_manual import UNIDADES, render_manual
from app_pages.followup_analise import render_operacao
from app_pages.followup_agendamentos import render_agendamentos
from components.tabela_orion import tabela_orion
from components.seletor_periodo import limites_periodo, seletor_periodo
from services.followup_configuracoes_service import (
    carregar_configuracoes_followup,
    inicializar_configuracoes_followup,
    listar_agendamentos_followup,
    salvar_configuracoes_followup,
    salvar_modelo_mensagem_followup,
    restaurar_padrao_followup,
)


ESTADOS = {
    "pendente": ("Pendentes", "Pendente"),
    "pausado": ("Pausados", "Pausado"),
    "processando": ("Em processamento", "Em processamento"),
    "enviado": ("Enviados", "Enviado"),
    "cancelado": ("Cancelados", "Cancelado"),
    "falha": ("Falhas", "Falha no envio"),
    "inconclusivo": ("Inconclusivos", "Resultado inconclusivo"),
}

def _intervalo(minutos):
    dias, resto = divmod(minutos, 1440)
    horas, resto = divmod(resto, 60)
    partes = [
        f"{valor} {singular if valor == 1 else plural}"
        for valor, singular, plural in (
            (dias, "dia", "dias"), (horas, "hora", "horas"), (resto, "minuto", "minutos"),
        )
        if valor
    ]
    return " e ".join(partes)


def _data_local(data, fuso):
    if data is None:
        return "—"
    if data.tzinfo is None:
        data = data.replace(tzinfo=timezone.utc)
    return data.astimezone(fuso).strftime("%d/%m/%Y %H:%M")


def _salvar(funcao, mensagem, **campos):
    try:
        funcao(**campos)
    except Exception as erro:
        st.error(f"Não foi possível salvar: {erro}")
    else:
        st.session_state[f"followup_sucesso_{campos['empresa_id']}"] = mensagem
        st.rerun()


def _campos_agenda(config):
    return {campo: config[campo] for campo in (
        "segunda_sexta_inicio", "segunda_sexta_fim", "sabado_ativo", "sabado_inicio", "sabado_fim", "domingo_ativo",
    )}


def _atalho(rotulo, aba, coluna):
    coluna.button(rotulo, key=f"followup_atalho_{aba}", on_click=st.session_state.__setitem__, args=("followup_aba", aba))


def _automatico(config, acesso, mensagens):
    st.subheader("Retome conversas iniciadas por anúncios")
    st.write("O Follow-up Automático lembra os clientes que vieram de um anúncio com clique para WhatsApp e ficaram sem responder.")
    with st.expander("Quem entra e quando os envios param"):
        st.markdown(
            "- Entra quem tem origem no anúncio confirmada e recebeu a primeira resposta da Sofia com envio confirmado.\n"
            "- Leads orgânicos e conversas cuja primeira resposta foi humana ficam fora dessa sequência.\n"
            "- As próximas tentativas param se o cliente responder ou pedir para sair, se um atendente assumir, "
            "se o Follow-up for desativado ou quando o limite configurado for atingido.\n"
            "- Um envio com resultado inconclusivo não é repetido automaticamente. Consulte o Histórico."
        )
    a, b = st.columns(2)
    _atalho("Editar mensagens", "Modelos de Mensagens", a)
    _atalho("Editar horários", "Configurações", b)
    if config is None:
        st.info("Crie a configuração padrão na aba Configurações.")
        return
    st.markdown("**Sequência salva**")
    janela_util = f"{config['segunda_sexta_inicio']:%H:%M} às {config['segunda_sexta_fim']:%H:%M}"
    sabado = f"{config['sabado_inicio']:%H:%M} às {config['sabado_fim']:%H:%M}" if config["sabado_ativo"] else "sem envio"
    domingo = janela_util if config["domingo_ativo"] else "sem envio"
    st.caption(f"Segunda a sexta · {janela_util} | Sábado · {sabado} | Domingo · {domingo} · {config['fuso_horario']}")
    por_tentativa = {modelo["numero_tentativa"]: modelo for modelo in mensagens}
    linhas = []
    for numero in range(1, config["quantidade_tentativas"] + 1):
        modelo = por_tentativa.get(numero)
        linhas.append({"Tentativa": numero, "Intervalo": _intervalo(modelo["intervalo_minutos"]) if modelo else "—",
                       "Mensagem": modelo["texto"] or "Sem mensagem" if modelo else "Sem mensagem",
                       "Situação": "Habilitada" if modelo and modelo["ativo"] and modelo["texto"] else "Indisponível"})
    tabela_orion("Sequência salva", linhas)
    st.caption("A primeira tentativa depende da confirmação da resposta da Sofia. As próximas contam a partir do envio anterior e respeitam a janela permitida.")
    with st.form(f"followup_automatico_{acesso['empresa_id']}"):
        opcoes, limite = st.columns(2)
        ativo = opcoes.checkbox("Ativar Follow-up nesta empresa", value=config["ativo"],
                                help="Libera o automático para clientes elegíveis e permite sequências manuais.")
        quantidade = limite.number_input("Limite de tentativas automáticas", 1, 10, config["quantidade_tentativas"],
                                         help="Máximo de mensagens automáticas por cliente. Só modelos habilitados podem ser enviados.")
        salvar = st.form_submit_button("Salvar configurações do automático", type="primary")
    if salvar:
        _salvar(
            salvar_configuracoes_followup, "Política de envio salva.",
            **acesso, **_campos_agenda(config), ativo=ativo, quantidade_tentativas=int(quantidade),
        )


def _modelos(config, mensagens, acesso):
    st.subheader("Mensagens por tentativa")
    if config is None:
        st.info("Crie a configuração padrão na aba Configurações.")
        return

    empresa_id = acesso["empresa_id"]
    por_tentativa = {modelo["numero_tentativa"]: modelo for modelo in mensagens}
    for numero in range(1, config["quantidade_tentativas"] + 1):
        modelo = por_tentativa.get(numero, {"intervalo_minutos": 180, "texto": "", "ativo": False})
        nome_intervalo = _intervalo(modelo["intervalo_minutos"])
        estado = "Habilitada" if modelo["ativo"] else "Desabilitada"
        with st.expander(f"Tentativa {numero} · {nome_intervalo} · {estado}", expanded=numero == 1):
            with st.form(f"followup_modelo_{empresa_id}_{numero}"):
                texto = st.text_area(
                    "Mensagem enviada ao cliente", value=modelo["texto"] or "", max_chars=4000,
                    height=120, key=f"followup_texto_{empresa_id}_{numero}",
                    help="Use um lembrete curto e claro que faça sentido para o cliente.",
                )
                tempo, situacao = st.columns(2)
                unidade = tempo.selectbox("Unidade do intervalo", list(UNIDADES), key=f"unidade_modelo_{empresa_id}_{numero}",
                                          help="Escolha minutos, horas ou dias para informar a espera.")
                intervalo = tempo.number_input(
                    "Intervalo antes do envio", 1, 43200 // UNIDADES[unidade],
                    max(1, modelo["intervalo_minutos"] // UNIDADES[unidade]),
                    key=f"followup_intervalo_{empresa_id}_{numero}",
                    help="Tempo mínimo de espera antes desta tentativa. O motor respeita a janela de envio.",
                )
                estado = situacao.selectbox(
                    "Estado da tentativa", ["Habilitada", "Desabilitada"],
                    index=0 if modelo["ativo"] else 1, key=f"followup_estado_{empresa_id}_{numero}",
                    help="Um modelo desabilitado fica indisponível para envio.",
                )
                salvar = st.form_submit_button("Salvar mensagem", type="primary")
            if texto:
                st.markdown(f'<div class="followup-previa">{escape(texto).replace(chr(10), "<br>")}</div>', unsafe_allow_html=True)
            if salvar:
                _salvar(
                    salvar_modelo_mensagem_followup, "Mensagem salva.",
                    **acesso, numero_tentativa=numero, intervalo_minutos=int(intervalo) * UNIDADES[unidade],
                    texto=texto, ativo=estado == "Habilitada",
                )


def _configuracoes(config, acesso):
    st.subheader("Horários de envio")
    empresa_id = acesso["empresa_id"]
    if config is None:
        st.info("O padrão Orion cria três tentativas e mantém o Follow-up desativado.")
        if st.button("Criar configuração padrão Orion", key=f"followup_inicializar_{empresa_id}", type="primary"):
            _salvar(inicializar_configuracoes_followup, "Configuração padrão criada.", **acesso)
        return

    st.caption(f"Fuso horário da empresa: {config['fuso_horario']}")
    with st.form(f"followup_horarios_{empresa_id}"):
        semana, sabado = st.columns(2)
        with semana:
            st.markdown("**Segunda a sexta-feira**")
            semana_inicio = st.time_input("Início em dias úteis", config["segunda_sexta_inicio"],
                                          help="Primeiro horário permitido de segunda a sexta.")
            semana_fim = st.time_input("Fim em dias úteis", config["segunda_sexta_fim"],
                                       help="Último horário permitido de segunda a sexta.")
        with sabado:
            st.markdown("**Sábado**")
            sabado_inicio = st.time_input("Início no sábado", config["sabado_inicio"], help="Vale se os envios no sábado estiverem ativos.")
            sabado_fim = st.time_input("Fim no sábado", config["sabado_fim"], help="Último horário de envio no sábado habilitado.")
        dias_sabado, dias_domingo = st.columns(2)
        sabado_ativo = dias_sabado.checkbox("Permitir disparos aos sábados", config["sabado_ativo"],
                                            help="Usa a janela de sábado informada acima.")
        domingo_ativo = dias_domingo.checkbox("Permitir disparos aos domingos", config["domingo_ativo"],
                                              help="Usa os mesmos horários dos dias úteis.")
        salvar = st.form_submit_button("Salvar horários", type="primary")
    if salvar:
        _salvar(
            salvar_configuracoes_followup, "Horários salvos.", **acesso,
            quantidade_tentativas=config["quantidade_tentativas"],
            segunda_sexta_inicio=semana_inicio, segunda_sexta_fim=semana_fim,
            sabado_ativo=sabado_ativo, sabado_inicio=sabado_inicio, sabado_fim=sabado_fim,
            domingo_ativo=domingo_ativo,
        )
    with st.expander("Restaurar padrão Orion"):
        st.caption("Esta ação restaura os modelos, intervalos e horários recomendados pela Orion Systems.")
        confirma = st.checkbox(
            "Confirmo a substituição dos modelos e horários pelo padrão e a desativação do Follow-up.",
            key=f"confirmar_restaurar_{empresa_id}",
        )
        if st.button("Restaurar padrão Orion", key=f"restaurar_{empresa_id}", disabled=not confirma):
            _salvar(restaurar_padrao_followup, "Padrão Orion restaurado com o Follow-up desativado.", **acesso)


def _historico(agendamentos, empresa_id, config, laboratorio):
    st.subheader("Agendamentos e resultados")
    if not agendamentos:
        st.info("Nenhum agendamento encontrado para esta empresa.")
        return
    nome_fuso = config["fuso_horario"] if config else "America/Sao_Paulo"
    try:
        fuso = ZoneInfo(nome_fuso)
    except ZoneInfoNotFoundError:
        fuso = timezone.utc
        nome_fuso = "UTC"
    st.caption(f"Horários em {nome_fuso}. Até os 200 registros mais recentes.")
    rotulos = {chave: valor[0] for chave, valor in ESTADOS.items()}
    filtro = st.selectbox(
        "Filtrar por situação", ["Todos", *rotulos.values()], key=f"followup_filtro_status_{empresa_id}",
    )
    c1, c2, c3 = st.columns(3)
    modo = c1.selectbox("Modalidade", ["Todas", "Automático", "Manual"], key=f"hist_modo_{empresa_id}")
    temperaturas = c2.multiselect("Temperatura", sorted({a["temperatura"] for a in agendamentos if a["temperatura"]}),
                                 key=f"hist_temp_{empresa_id}", placeholder="Selecione as opções")
    vendedores = c3.multiselect("Vendedor", sorted({a["vendedor"] for a in agendamentos if a["vendedor"]}),
                                key=f"hist_vend_{empresa_id}", placeholder="Selecione as opções")
    opcao, de, ate = seletor_periodo(f"hist_periodo_{empresa_id}", "Período do agendamento")
    try:
        inicio, fim = limites_periodo(opcao, datetime.now(fuso).date(), de, ate)
    except ValueError as erro:
        st.info(str(erro))
        return
    registros = []
    for item in agendamentos:
        estado = item["status"]
        if filtro != "Todos" and rotulos.get(estado) != filtro:
            continue
        modalidade = "Manual" if item["modalidade"] == "manual" else "Automático"
        if modo != "Todas" and modo != modalidade:
            continue
        if temperaturas and item["temperatura"] not in temperaturas or vendedores and item["vendedor"] not in vendedores:
            continue
        agendado = item["agendado_para"].astimezone(fuso).date() if item["agendado_para"] else None
        if (inicio or fim) and (agendado is None or (inicio and agendado < inicio) or (fim and agendado > fim)):
            continue
        situacao = ESTADOS.get(estado, ("", "—"))[1]
        if laboratorio and estado == "enviado":
            situacao = "Enviado (simulado)"
        registros.append({
            "Cliente": item["cliente_nome"] or "—",
            "Modalidade": modalidade,
            "Temperatura": item["temperatura"] or "—",
            "Vendedor": item["vendedor"] or "—",
            "Tentativa": item["numero_tentativa"],
            "Situação": situacao,
            "Agendado para": _data_local(item["agendado_para"], fuso),
            "Enviado em": _data_local(item["enviado_em"], fuso),
            "Cancelado em": _data_local(item["cancelado_em"], fuso),
            "Pausas": item.get("quantidade_pausas") or 0,
            "Ultima pausa": _data_local(
                item.get("pausado_em"), fuso
            ),
            "Pausado por (ID)": (
                item.get("pausado_por_usuario_id") or "-"
            ),
            "Ultima retomada": _data_local(
                item.get("retomado_em"), fuso
            ),
            "Retomado por (ID)": (
                item.get("retomado_por_usuario_id") or "-"
            ),
            "Reagendamentos": item.get("quantidade_reagendamentos") or 0,
            "Horario anterior": _data_local(
                item.get("agendado_para_anterior"), fuso
            ),
            "Ultima alteracao": _data_local(
                item.get("reagendado_em"), fuso
            ),
            "Alterado por (ID)": (
                item.get("reagendado_por_usuario_id") or "-"
            ),
            "Cancelado por (ID)": item.get("cancelado_por_usuario_id") or "-",
            "Motivo do cancelamento": {
                "cancelamento_manual": "Cancelamento pelo usuario",
            }.get(item.get("motivo_cancelamento"), item.get("motivo_cancelamento") or "-"),
            "Resposta após envio": _data_local(item["resposta_em"], fuso),
            "Tentativas de envio": item["tentativas_envio"] if item["tentativas_envio"] is not None else "—",
            "Motivo da falha": item["erro_envio"] or "—",
        })
    if registros:
        tabela_orion("Histórico de disparos", registros)
    else:
        st.info("Nenhum registro com a situação selecionada.")


def render_followup():
    nivel = st.session_state.get("nivel")
    empresa_id = st.session_state.get("empresa_ativa_id", st.session_state.get("empresa_id"))
    if nivel not in {"orion_admin", "parceiro_admin", "admin_empresa", "usuario", "vendedor"}:
        st.error("Acesso restrito.")
        return
    if not empresa_id:
        st.warning("Selecione uma empresa para continuar.")
        return

    if nivel in {"usuario", "vendedor"}:
        usuario_id = st.session_state.get("usuario_id")

        if not usuario_id:
            st.error("Usuario nao autenticado.")
            return

        acesso = dict(
            empresa_id=empresa_id,
            nivel=nivel,
            empresa_login_id=st.session_state.get("empresa_login_id"),
        )

        acesso_carteira = dict(acesso, usuario_id=usuario_id)

        try:
            dados = carregar_configuracoes_followup(**acesso)
            historico = listar_agendamentos_followup(**acesso_carteira)
            ativos = listar_agendamentos_followup(
                **acesso_carteira, somente_ativos=True
            )
        except PermissionError:
            st.error("Empresa nao autorizada.")
            return
        except Exception:
            st.error("Nao foi possivel carregar o Follow-up.")
            return

        config = dados["configuracao"]

        st.html(Path(__file__).resolve().parents[1] / "styles/followup.css")

        with st.container(key="followup_painel"):
            st.title("Follow-up")
            st.caption("Minha carteira de clientes")

            manual, agenda, aba_historico = st.tabs([
                "Manual (Seletivo)",
                "Agendamentos",
                "Hist\u00f3rico de Disparos",
            ], key=f"followup_vendedor_{empresa_id}_{usuario_id}",
                on_change="rerun")

            with manual:
                if manual.open:
                    render_manual(config, dados["mensagens"], acesso)

            with agenda:
                if agenda.open:
                    render_agendamentos(
                        ativos, config, acesso_carteira,
                        historico=historico,
                    )

            with aba_historico:
                if aba_historico.open:
                    _historico(
                        historico, empresa_id, config,
                        os.getenv("ORION_FOLLOWUP_LAB") == "1",
                    )

        return

    acesso = dict(empresa_id=empresa_id, nivel=nivel, empresa_login_id=st.session_state.get("empresa_login_id"))
    try:
        dados = carregar_configuracoes_followup(**acesso)
        agendamentos = listar_agendamentos_followup(**acesso)
    except PermissionError:
        st.error("Empresa não autorizada para este usuário.")
        return
    except Exception as erro:
        st.error(f"Erro ao carregar o Follow-up: {erro}")
        return

    config = dados["configuracao"]
    empresa_nome = (
        st.session_state.get("empresa_ativa_nome")
        or f"Empresa #{empresa_id}"
    )
    laboratorio = os.getenv("ORION_FOLLOWUP_LAB") == "1"
    st.html(Path(__file__).resolve().parents[1] / "styles/followup.css")
    with st.container(key="followup_painel"):
        st.title("Follow-up")
        if laboratorio:
            st.info("Laboratório local · Os disparos exibidos neste ambiente são simulados.")
        if sucesso := st.session_state.pop(f"followup_sucesso_{empresa_id}", None):
            st.success(sucesso)

        abas = ["Visão Geral", "Automático", "Manual (Seletivo)", "Agendamentos", "Modelos de Mensagens",
                "Histórico de Disparos", "Configurações"]
        inicial = st.session_state.get("followup_aba", abas[0])
        geral, automatico, manual, agenda, modelos, historico, configuracoes = st.tabs(
            abas, key="followup_aba", default=inicial, on_change="rerun",
        )
        with geral:
            estado_empresa = "Sem configuração" if config is None else "Ativo" if config["ativo"] else "Desativado"
            st.caption(f"Follow-up Automático · {estado_empresa}")
            if geral.open:
                render_operacao(config, acesso)
        with automatico:
            _automatico(config, acesso, dados["mensagens"])
        with manual:
            if manual.open:
                render_manual(config, dados["mensagens"], acesso)
        st.caption(f"Empresa ativa: {empresa_nome}")
        with agenda:
            if agenda.open:
                try:
                    ativos = listar_agendamentos_followup(
                        **acesso, somente_ativos=True
                    )
                except PermissionError:
                    st.error("Empresa nao autorizada.")
                except Exception:
                    st.error(
                        "Nao foi possivel carregar os agendamentos ativos."
                    )
                else:
                    render_agendamentos(
                        ativos, config, acesso,
                        historico=agendamentos,
                    )
        with modelos:
            _modelos(config, dados["mensagens"], acesso)
        with historico:
            _historico(agendamentos, empresa_id, config, laboratorio)
        with configuracoes:
            _configuracoes(config, acesso)
