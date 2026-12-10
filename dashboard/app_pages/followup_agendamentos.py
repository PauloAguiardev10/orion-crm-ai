import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests
import streamlit as st

from services.central_whatsapp_auth import gerar_token_central


def _cancelar(empresa_id, ids):
    token = gerar_token_central(
        usuario_id=st.session_state["usuario_id"],
        empresa_id=st.session_state["empresa_login_id"],
    )

    origem = (
        os.getenv("ORION_FOLLOWUP_API_URL")
        or os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000")
    )

    resposta = requests.post(
        origem.rstrip("/") + "/api/followup/manual/cancelar",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "empresa_id": empresa_id,
            "agendamentos": ids,
        },
        timeout=45,
    )

    resposta.raise_for_status()
    return resposta.json()["resultados"]


def _formatar_data(data, fuso):
    if data is None:
        return "Sem horario definido"

    if data.tzinfo is None:
        data = data.replace(tzinfo=timezone.utc)

    return data.astimezone(fuso).strftime("%d/%m/%Y as %H:%M")



def _reagendar(empresa_id, agendamento_id, nova_data):
    token = gerar_token_central(
        usuario_id=st.session_state["usuario_id"],
        empresa_id=st.session_state["empresa_login_id"],
    )

    origem = (
        os.getenv("ORION_FOLLOWUP_API_URL")
        or os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000")
    )

    resposta = requests.post(
        origem.rstrip("/") + "/api/followup/manual/reagendar",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "empresa_id": empresa_id,
            "agendamento_id": agendamento_id,
            "nova_data": nova_data.isoformat(),
        },
        timeout=45,
    )

    resposta.raise_for_status()
    return resposta.json()



def _alterar_pausa(
    empresa_id, agendamento_id, acao, nova_data=None
):
    if acao not in ("pausar", "retomar"):
        raise ValueError("Acao invalida.")

    token = gerar_token_central(
        usuario_id=st.session_state["usuario_id"],
        empresa_id=st.session_state["empresa_login_id"],
    )

    origem = (
        os.getenv("ORION_FOLLOWUP_API_URL")
        or os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000")
    )

    dados = {
        "empresa_id": empresa_id,
        "agendamento_id": agendamento_id,
    }

    if nova_data is not None:
        dados["nova_data"] = nova_data.isoformat()

    resposta = requests.post(
        origem.rstrip("/") + "/api/followup/manual/" + acao,
        headers={"Authorization": f"Bearer {token}"},
        json=dados,
        timeout=45,
    )

    resposta.raise_for_status()
    return resposta.json()


@st.dialog("Programar agendamento")
def _editar_agendamento(item, empresa_id, fuso, prefixo):
    agendamento_id = item["id"]
    retomando = item["status"] == "pausado"
    atual = item["agendado_para"]

    st.subheader(
        "Retomar agendamento" if retomando
        else "Editar agendamento"
    )

    if atual.tzinfo is None:
        atual = atual.replace(tzinfo=timezone.utc)

    atual = atual.astimezone(fuso)
    agora = datetime.now(fuso)

    st.markdown("**Cliente:** " + (item["cliente_nome"] or "Cliente"))

    st.caption(
        "Agendamento atual: " + _formatar_data(atual, fuso)
    )

    st.caption(f"Fuso horario: {fuso.key}")

    a, b = st.columns(2)

    data = a.date_input(
        "Nova data",
        value=max(atual.date(), agora.date()),
        min_value=agora.date(),
        format="DD/MM/YYYY",
        key=f"{prefixo}_data_{agendamento_id}",
    )

    hora = b.time_input(
        "Novo horario",
        value=atual.time().replace(second=0, microsecond=0),
        step=60,
        key=f"{prefixo}_hora_{agendamento_id}",
    )

    st.info(
        "A nova data deve respeitar os horarios "
        "de funcionamento configurados pela empresa."
    )

    a, b = st.columns(2)

    if a.button(
        "Voltar",
        key=f"{prefixo}_editar_voltar_{agendamento_id}",
    ):
        st.rerun()

    if b.button(
        "Confirmar retomada" if retomando else "Salvar alteracao",
        type="primary",
        key=f"{prefixo}_editar_salvar_{agendamento_id}",
    ):
        nova_data = datetime.combine(data, hora, tzinfo=fuso)

        if nova_data <= datetime.now(fuso):
            st.warning("Escolha uma data e horario futuros.")
            return

        try:
            if retomando:
                resultado = _alterar_pausa(
                    empresa_id, agendamento_id,
                    "retomar", nova_data
                )
            else:
                resultado = _reagendar(
                    empresa_id, agendamento_id, nova_data
                )

            if resultado["sucesso"]:
                st.session_state[f"{prefixo}_retorno"] = (
                    True,
                    "Agendamento retomado com sucesso."
                    if retomando else
                    "Agendamento atualizado com sucesso.",
                )
                st.rerun()

            mensagens = {
                "nova_programacao_necessaria":
                    "Escolha uma nova data e horario.",
                "agendamento_nao_pausado":
                    "Este agendamento nao esta mais pausado.",
                "data_deve_ser_futura":
                    "Escolha uma data e horario futuros.",
                "horario_fora_do_periodo_permitido":
                    "Horario fora do expediente configurado.",
                "agendamento_nao_editavel":
                    "Este agendamento nao pode mais ser editado.",
                "followup_empresa_desativado":
                    "O Follow-up desta empresa esta desativado.",
                "cliente_respondeu_apos_inicio_manual":
                    "O cliente respondeu apos o inicio da sequencia.",
                "agendamento_nao_encontrado":
                    "Agendamento indisponivel.",
                "atendimento_humano_assumiu":
                    "A conversa esta em atendimento humano.",
            }

            st.warning(
                mensagens.get(
                    resultado.get("situacao"),
                    "Agendamento indisponivel para alteracao. "
                    "Atualize a lista e verifique a situacao.",
                )
            )

        except (requests.RequestException, ValueError, KeyError):
            st.error(
                "Nao foi possivel confirmar a alteracao. "
                "Atualize a lista antes de tentar novamente."
            )



@st.dialog("Confirmar cancelamento")
def _confirmar_cancelamento(itens, empresa_id, fuso, prefixo):
    ids = [item["id"] for item in itens]

    st.warning(
        f"Deseja cancelar {len(ids)} agendamento(s)?"
    )

    st.write("Confira os clientes selecionados:")

    for item in itens:
        st.text(
            (item["cliente_nome"] or "Cliente")
            + " | "
            + _formatar_data(item["agendado_para"], fuso)
        )

    st.info(
        "As mensagens ainda nao enviadas desta sequencia "
        "serao canceladas. Os registros permanecerao no historico."
    )

    a, b = st.columns(2)

    if a.button(
        "Voltar",
        key=f"{prefixo}_modal_voltar",
    ):
        st.rerun()

    if b.button(
        "Confirmar cancelamento",
        type="primary",
        key=f"{prefixo}_modal_confirmar",
    ):
        if (
            st.session_state.get("empresa_ativa_id")
            or st.session_state.get("empresa_id")
        ) != empresa_id:
            st.error("A empresa ativa foi alterada.")
            return

        try:
            resultados = _cancelar(empresa_id, ids)

            total = sum(
                bool(item["sucesso"])
                for item in resultados
            )

            st.session_state[f"{prefixo}_retorno"] = (
                total == len(ids),
                f"{total} de {len(ids)} agendamento(s) "
                "cancelados ou ja cancelados.",
            )

        except (requests.RequestException, ValueError, KeyError):
            st.session_state[f"{prefixo}_retorno"] = (
                False,
                "Nao foi possivel confirmar todos os "
                "cancelamentos. Consulte a lista atualizada "
                "antes de tentar novamente.",
            )

        st.rerun()


def render_agendamentos(
    agendamentos, config, acesso, *, historico=None
):
    historico = historico if historico is not None else agendamentos
    empresa_id = acesso["empresa_id"]
    prefixo = f"gerenciar_followup_{empresa_id}"
    st.session_state.pop(f"{prefixo}_confirmacao", None)

    st.subheader("Gerenciar agendamentos")
    st.caption(
        "Acompanhe, edite, pause, retome ou cancele "
        "seus agendamentos de Follow-up."
    )

    if retorno := st.session_state.pop(f"{prefixo}_retorno", None):
        sucesso, mensagem = retorno

        if sucesso:
            st.success(mensagem)
        else:
            st.warning(mensagem)

    pendentes = [
        item for item in agendamentos
        if item["status"] == "pendente"
    ]

    pausados = [
        item for item in agendamentos
        if item["status"] == "pausado"
    ]

    processando = [
        item for item in agendamentos
        if item["status"] == "processando"
    ]

    enviados = [
        item for item in historico
        if item["status"] == "enviado"
    ]

    cancelados = [
        item for item in historico
        if item["status"] == "cancelado"
    ]

    a, b, c = st.columns(3)
    a.metric("Pendentes", len(pendentes))
    b.metric("Pausados", len(pausados))
    c.metric("Em processamento", len(processando))

    a, b = st.columns(2)
    a.metric("Enviados recentes", len(enviados))
    b.metric("Cancelados recentes", len(cancelados))

    st.caption(
        "Pendentes, pausados e em processamento: todos os ativos. "
        "Enviados e cancelados: ultimos 200 registros do historico."
    )

    st.divider()

    if not pendentes and not pausados:
        st.info("Nenhum agendamento pendente ou pausado nos registros carregados.")
        return

    fuso = ZoneInfo(
        config["fuso_horario"] if config else "America/Sao_Paulo"
    )

    a, b = st.columns(2)

    busca = a.text_input(
        "Buscar cliente",
        placeholder="Digite o nome do cliente",
        key=f"{prefixo}_busca",
    )

    modalidade = b.selectbox(
        "Tipo de Follow-up",
        ["Todos", "Manual", "Automatico"],
        key=f"{prefixo}_modalidade",
    )

    situacao = st.selectbox(
        "Situacao do agendamento",
        ["Todos", "Pendentes", "Pausados"],
        key=f"{prefixo}_situacao",
    )

    filtrados = [
        item for item in pendentes + pausados
        if (
            situacao == "Todos"
            or (
                situacao == "Pendentes"
                and item["status"] == "pendente"
            )
            or (
                situacao == "Pausados"
                and item["status"] == "pausado"
            )
        )
        and busca.casefold() in (item["cliente_nome"] or "").casefold()
        and (
            modalidade == "Todos"
            or (
                modalidade == "Manual"
                and item["modalidade"] == "manual"
            )
            or (
                modalidade == "Automatico"
                and item["modalidade"] == "automatico"
            )
        )
    ]

    if not filtrados:
        st.info("Nenhum agendamento corresponde aos filtros.")
        return

    registros_por_pagina = 20
    total_registros = len(filtrados)

    total_paginas = max(
        1,
        (total_registros + registros_por_pagina - 1)
        // registros_por_pagina,
    )

    chave_pagina = f"{prefixo}_pagina"

    if chave_pagina not in st.session_state:
        st.session_state[chave_pagina] = 1

    st.session_state[chave_pagina] = max(
        1,
        min(st.session_state[chave_pagina], total_paginas),
    )

    a, b = st.columns([3, 1])

    a.caption(
        f"{total_registros} agendamento(s) encontrado(s)"
    )

    pagina = b.number_input(
        "Pagina",
        min_value=1,
        max_value=total_paginas,
        step=1,
        key=chave_pagina,
        disabled=total_paginas == 1,
    )

    inicio = (int(pagina) - 1) * registros_por_pagina
    fim = min(inicio + registros_por_pagina, total_registros)

    itens_pagina = filtrados[inicio:fim]

    st.caption(
        f"Exibindo {inicio + 1} a {fim} de {total_registros}"
        f" | Pagina {pagina} de {total_paginas}"
    )

    todos = st.checkbox(
        "Selecionar todos desta pagina",
        key=f"{prefixo}_todos_{pagina}",
    )

    selecionados = []

    for item in itens_pagina:
        agendamento_id = item["id"]

        with st.container(border=True, key=f"orion_agendamento_{empresa_id}_{agendamento_id}"):
            a, b = st.columns([1, 9])

            marcado = a.checkbox(
                "Selecionar",
                key=f"{prefixo}_item_{agendamento_id}_{todos}",
                value=todos,
                disabled=todos,
                label_visibility="collapsed",
            )

            if marcado:
                selecionados.append(agendamento_id)

            with b:
                st.markdown(
                    "**" + (item["cliente_nome"] or "Cliente") + "**"
                )

                tipo = (
                    "Manual"
                    if item["modalidade"] == "manual"
                    else "Automatico"
                )

                st.write(
                    _formatar_data(item["agendado_para"], fuso)
                )

                st.caption(
                    f"{tipo} | Tentativa {item['numero_tentativa']}"
                    f" | {item['vendedor'] or 'Sem vendedor'}"
                )

                pausado = item["status"] == "pausado"

                if pausado:
                    st.warning("Pausado - disparos suspensos")
                else:
                    st.caption("Situacao: Pendente")

                editar, pausa, cancelar = st.columns(3)

                if editar.button(
                    "Retomar" if pausado else "Editar",
                    key=f"{prefixo}_editar_{agendamento_id}",
                ):
                    _editar_agendamento(
                        item, empresa_id, fuso, prefixo
                    )

                if not pausado and pausa.button(
                    "Pausar",
                    key=f"{prefixo}_pausar_{agendamento_id}",
                ):
                    try:
                        resultado = _alterar_pausa(
                            empresa_id, agendamento_id, "pausar"
                        )

                        sucesso = bool(resultado["sucesso"])

                        mensagens = {
                            "envio_ja_iniciado":
                                "O envio ja foi iniciado.",
                            "agendamento_nao_pausavel":
                                "Este agendamento nao pode ser pausado.",
                            "agendamento_nao_encontrado":
                                "Agendamento indisponivel.",
                        }

                        st.session_state[f"{prefixo}_retorno"] = (
                            sucesso,
                            "Agendamento pausado com sucesso."
                            if sucesso else mensagens.get(
                                resultado.get("situacao"),
                                "Nao foi possivel pausar o agendamento."
                            ),
                        )

                    except (requests.RequestException, ValueError, KeyError):
                        st.session_state[f"{prefixo}_retorno"] = (
                            False,
                            "Nao foi possivel confirmar a pausa. "
                            "Consulte a lista atualizada.",
                        )

                    st.rerun()

                if cancelar.button(
                    "Cancelar",
                    key=f"{prefixo}_cancelar_{agendamento_id}",
                ):
                    _confirmar_cancelamento(
                        [item], empresa_id, fuso, prefixo
                    )

    st.caption(
        f"{len(selecionados)} agendamento(s) "
        "selecionado(s) nesta pagina"
    )

    if st.button(
        "Cancelar selecionados",
        disabled=not selecionados,
        key=f"{prefixo}_cancelar_lote",
    ):
        itens_selecionados = [
            item for item in itens_pagina
            if item["id"] in selecionados
        ]

        _confirmar_cancelamento(
            itens_selecionados, empresa_id, fuso, prefixo
        )
