import json
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from zoneinfo import ZoneInfo
from unicodedata import normalize

import requests
import streamlit as st

from services.central_whatsapp_auth import gerar_token_central
from components.seletor_periodo import limites_periodo, seletor_periodo
from components.tabela_orion import celula_orion, tabela_orion
from services.followup_configuracoes_service import listar_leads_followup_manual, listar_opcoes_followup_manual


UNIDADES = {"Minutos": 1, "Horas": 60, "Dias": 1440}
TEMPERATURAS = ("Todas as temperaturas", "Quente", "Morna", "Fria", "Não classificada")
MOTIVOS = {
    "followup_empresa_desativado": "Follow-up desativado nesta empresa",
    "lead_sem_conversa_valida": "Sem conversa de WhatsApp vinculada",
    "conversa_divergente": "Vínculo da conversa indisponível",
    "contato_sem_permissao": "Contato descadastrado ou sem permissão",
    "atendimento_humano_assumiu": "Conversa encaminhada ou assumida por atendente",
    "destinatario_invalido": "Identificador de WhatsApp inválido",
    "conexao_divergente": "Conexão da conversa indisponível",
    "conexao_do_responsavel_indisponivel": "Sem conexão ativa vinculada ao responsável",
    "sem_relacionamento_registrado": "Sem contato anterior registrado",
    "sequencia_ativa_ou_inconclusiva": "Já tem sequência ativa ou envio inconclusivo",
    "cliente_respondeu_apos_inicio_manual": "O cliente respondeu após o agendamento",
}
MOTIVOS.update({
    "lead_sem_conversa_valida": "Cliente indispon\u00edvel",
    "cliente_fora_da_carteira": "Cliente de outro vendedor",
    "cliente_sem_responsavel": "Cliente sem vendedor respons\u00e1vel",
    "cliente_sem_cadastro_vinculado": "Cadastro do cliente incompleto",
    "selecionar_conexao_comercial": "Mais de um WhatsApp comercial dispon\u00edvel",
    "conversa_comercial_duplicada": "Mais de uma conversa encontrada",
    "telefone_nao_confirmado": "N\u00famero de WhatsApp n\u00e3o confirmado",
    "destinatario_invalido": "Telefone inv\u00e1lido",
})

ORIENTACOES = {
    "followup_empresa_desativado": "Ative o Follow-up na aba Automático, se a empresa estiver pronta para enviar.",
    "lead_sem_conversa_valida": "Confirme no cadastro se o cliente tem uma conversa de WhatsApp vinculada.",
    "conversa_divergente": "Peça ao administrador para revisar o vínculo do cliente com a conversa.",
    "contato_sem_permissao": "Respeite o descadastramento e aguarde uma nova autorização explícita do cliente.",
    "atendimento_humano_assumiu": "Continue o atendimento pela conversa com o responsável.",
    "destinatario_invalido": "Revise o contato na conversa e confirme o destinatário de WhatsApp.",
    "conexao_divergente": "Peça ao administrador para revisar a conexão vinculada à conversa.",
    "conexao_do_responsavel_indisponivel": "Peça ao administrador para revisar o responsável e a conexão de WhatsApp dele.",
    "sem_relacionamento_registrado": "Use o Follow-up após haver contato legítimo registrado com o cliente.",
    "sequencia_ativa_ou_inconclusiva": "Consulte o Histórico antes de agendar novamente.",
    "cliente_respondeu_apos_inicio_manual": "Leia a resposta na conversa e continue o atendimento.",
}
ORIENTACOES.update({
    "lead_sem_conversa_valida": "Confira o cadastro do cliente.",
    "cliente_fora_da_carteira": "Selecione um cliente da sua carteira.",
    "cliente_sem_responsavel": "Atribua um vendedor ao cliente.",
    "cliente_sem_cadastro_vinculado": "Revise o cadastro do cliente.",
    "selecionar_conexao_comercial": "Solicite a revis\u00e3o dos WhatsApps comerciais ao gestor.",
    "conversa_comercial_duplicada": "Solicite a revis\u00e3o do cadastro ao gestor.",
    "telefone_nao_confirmado": "Confira o telefone cadastrado.",
    "destinatario_invalido": "Confira o telefone do cliente.",
})

ETAPAS = ("Selecionar clientes", "Configurar mensagens", "Definir agendamento", "Revisar e confirmar")


def abrir_followup_manual(lead_id):
    empresa_id = st.session_state.get("empresa_id")
    st.session_state["followup_lead_selecionado"] = (empresa_id, int(lead_id))
    rascunho = st.session_state.get(f"manual_rascunho_{empresa_id}")
    if rascunho:
        rascunho.update(etapa=0, restaurar_filtros=True)
    st.session_state["followup_aba"] = "Manual (Seletivo)"
    st.session_state["menu_principal_followup_v2"] = "🎯 Follow-up"


def _local(data, fuso):
    if data is None:
        return None
    return (data if data.tzinfo else data.replace(tzinfo=timezone.utc)).astimezone(fuso)


def _texto_normalizado(valor):
    return "".join(c for c in normalize("NFKD", (valor or "").casefold()) if not 0x300 <= ord(c) <= 0x36f)


def _temperatura(lead):
    valor = (lead["temperatura"] or "").strip().capitalize()
    return valor if valor in TEMPERATURAS[1:4] else "Não classificada"


def _definir_temperatura(prefixo, temperatura):
    st.session_state[f"{prefixo}_temperatura"] = temperatura
    st.session_state.setdefault(f"{prefixo}_aplicados", {})["temperatura"] = temperatura


def _limpar(prefixo):
    for chave in tuple(st.session_state):
        if chave.startswith(prefixo + "_"):
            del st.session_state[chave]


def _filtros(leads, opcoes, prefixo, fuso):
    agora = datetime.now(fuso)
    for coluna, temperatura, cor in zip(st.columns(3), TEMPERATURAS[1:4], ("quente", "morna", "fria")):
        quantidade = sum(_temperatura(lead) == temperatura for lead in leads)
        with coluna.container(key=f"followup_card_{cor}"):
            st.button(f"{temperatura} · {quantidade}", width="stretch", key=f"{prefixo}_card_{cor}",
                      on_click=_definir_temperatura, args=(prefixo, temperatura))
    st.caption("Temperaturas dos leads cadastrados nesta empresa.")
    with st.form(f"{prefixo}_form"):
        a, b = st.columns(2)
        nome = a.text_input("Nome do cliente", placeholder="Digite o nome ou parte dele", key=f"{prefixo}_nome")
        telefone = b.text_input("Telefone", placeholder="Digite o DDD ou parte do número", key=f"{prefixo}_telefone")
        colunas = st.columns(3)
        temperatura = colunas[0].selectbox("Temperatura", TEMPERATURAS, key=f"{prefixo}_temperatura")
        campos = (("vendedor", "Vendedor"), ("origem", "Origem"), ("servico", "Serviço de interesse"),
                  ("status", "Situação comercial"))
        valores = {}
        for i, (campo, titulo) in enumerate(campos, 1):
            disponiveis = opcoes.get(campo, set()) | {lead[campo] for lead in leads if lead[campo]}
            valores[campo] = colunas[i % 3].multiselect(
                titulo, sorted(disponiveis), placeholder="Selecione as opções", key=f"{prefixo}_{campo}",
            )
        scores = [lead["score"] for lead in leads if lead["score"] is not None]
        faixa = (min(scores + [0]), max(scores + [100]))
        score = colunas[2].slider("Faixa de pontuação", *faixa, faixa, key=f"{prefixo}_score")
        horas = colunas[2].number_input("Sem resposta há pelo menos (horas)", min_value=0, key=f"{prefixo}_horas")
        periodo = seletor_periodo(f"{prefixo}_periodo", "Período de entrada", sempre_datas=True)
        aplicar = st.form_submit_button("Aplicar filtros", type="primary")
    limpar = st.button("Limpar filtros", key=f"{prefixo}_limpar", on_click=_limpar, args=(prefixo,))
    if aplicar and not limpar:
        try:
            limites_periodo(periodo[0], agora.date(), periodo[1], periodo[2])
        except ValueError as erro:
            st.error(str(erro))
        else:
            st.session_state[f"{prefixo}_aplicados"] = dict(
                **valores, temperatura=temperatura, nome=nome, telefone=telefone, score=score, horas=horas,
                periodo=periodo,
            )
    filtros = st.session_state.get(f"{prefixo}_aplicados", {})
    opcao, de, ate = filtros.get("periodo", ("Todo o período", "", ""))
    inicio, fim = limites_periodo(opcao, agora.date(), de, ate)
    nome = _texto_normalizado(filtros.get("nome", "").strip())
    telefone = "".join(c for c in filtros.get("telefone", "") if c.isdecimal())
    filtrados = []
    for lead in leads:
        if any(filtros.get(campo) and lead[campo] not in filtros[campo] for campo, _ in campos):
            continue
        if filtros.get("temperatura", TEMPERATURAS[0]) not in (TEMPERATURAS[0], _temperatura(lead)):
            continue
        if nome not in _texto_normalizado(lead["nome"]) or telefone not in "".join(c for c in lead["telefone"] or "" if c.isdecimal()):
            continue
        minimo, maximo = filtros.get("score", faixa)
        if (minimo, maximo) != faixa and (lead["score"] is None or not minimo <= lead["score"] <= maximo):
            continue
        entrada = _local(lead["entrada"], fuso)
        if inicio and (entrada is None or not inicio <= entrada.date() <= fim):
            continue
        enviado = _local(lead["ultimo_envio"], fuso)
        recebido = _local(lead["ultima_entrada"], fuso)
        espera = filtros.get("horas", 0)
        if espera and (enviado is None or (recebido and recebido > enviado) or (agora - enviado).total_seconds() < espera * 3600):
            continue
        filtrados.append(lead)
    return filtrados


def _consultar_conexoes_comerciais(empresa_id, ids):
    token = gerar_token_central(
        usuario_id=st.session_state["usuario_id"],
        empresa_id=st.session_state["empresa_login_id"],
    )
    origem = os.getenv("ORION_FOLLOWUP_API_URL") or os.getenv(
        "ORION_API_INTERNA_URL", "http://127.0.0.1:8000"
    )
    resultados = {}

    for i in range(0, len(ids), 500):
        resposta = requests.post(
            origem.rstrip("/") + "/api/followup/manual/conexoes",
            headers={"Authorization": f"Bearer {token}"},
            json={"empresa_id": empresa_id, "leads": ids[i:i + 500]},
            timeout=30,
        )
        resposta.raise_for_status()
        resultados.update({
            int(k): v for k, v in resposta.json().items()
        })

    return resultados


def _consultar_elegibilidade(empresa_id, ids, conexoes=None):
    token = gerar_token_central(usuario_id=st.session_state["usuario_id"], empresa_id=st.session_state["empresa_login_id"])
    origem = os.getenv("ORION_FOLLOWUP_API_URL") or os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000")
    resultados = {}
    for posicao in range(0, len(ids), 500):
        resposta = requests.post(
            origem.rstrip("/") + "/api/followup/manual/elegibilidade",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "empresa_id": empresa_id,
                "leads": ids[posicao:posicao + 500],
                "conexoes": {
                    k: v for k, v in (conexoes or {}).items()
                    if k in ids[posicao:posicao + 500]
                },
            }, timeout=30,
        )
        resposta.raise_for_status()
        resultados.update({int(chave): valor for chave, valor in resposta.json().items()})
    return resultados


def _selecionar(leads, motivos, prefixo, fuso, preselecionado):
    elegiveis = {lead["id"] for lead in leads if motivos.get(lead["id"]) == "elegivel_manual"}
    selecionados = set(st.session_state.get(f"{prefixo}_selecao", [])) & elegiveis
    if preselecionado in elegiveis:
        selecionados.add(preselecionado)
    a, b, c = st.columns(3)
    ordem = a.selectbox("Ordenar por", ("Entrada mais recente", "Maior pontuação", "Nome do cliente"), key=f"{prefixo}_ordem")
    if ordem == "Maior pontuação":
        leads = sorted(leads, key=lambda l: (l["score"] is not None, l["score"] or 0), reverse=True)
    elif ordem == "Nome do cliente":
        leads = sorted(leads, key=lambda l: _texto_normalizado(l["nome"]))
    tamanho = 20
    paginas = (len(leads) + tamanho - 1) // tamanho
    pagina = b.selectbox("Página", range(1, paginas + 1), format_func=lambda p: f"{p} de {paginas}",
                         key=f"{prefixo}_pagina_{paginas}")
    todos = c.checkbox("Selecionar todos os elegíveis", key=f"{prefixo}_todos")
    atuais = leads[(pagina - 1) * tamanho:pagina * tamanho]

    def linha(lead):
        data = _local(lead["ultimo_contato"], fuso)
        return {
            "Cliente": lead["nome"] or "—", "Telefone": lead["telefone"] or "—",
            "Temperatura": _temperatura(lead), "Pontuação": lead["score"],
            "Vendedor": lead["vendedor"] or "—", "Situação comercial": lead["status"] or "—",
            "Último contato": data.strftime("%d/%m/%Y %H:%M") if data else "—",
        }

    aptos = [lead for lead in atuais if lead["id"] in elegiveis]
    if aptos:
        st.markdown("**Elegíveis para seleção**")
        larguras = (0.8, 1.45, 1.2, 1.15, 1.05, 1.15, 1.4, 1.3)
        with st.container(key="orion_selecao_leads"):
            with st.container(key="orion_cabecalho"):
                for coluna, titulo in zip(st.columns(larguras, gap="small"), ("Seleção", *linha(aptos[0]))):
                    coluna.html(f'<span class="orion-titulo-celula">{escape(titulo)}</span>')
            for i, lead in enumerate(aptos):
                lead_id = lead["id"]
                valores = linha(lead)
                chave = f"{prefixo}_lead_{lead_id}"
                chave_caixa = f"{chave}_todos" if todos else chave
                if chave_caixa not in st.session_state or lead_id == preselecionado:
                    st.session_state[chave_caixa] = todos or lead_id in selecionados
                with st.container(key=f"orion_linha_{i % 2}_{lead_id}"):
                    caixa, *colunas = st.columns(larguras, gap="small", vertical_alignment="center")
                    marcado = caixa.checkbox(
                        f"Selecionar lead {valores['Cliente']} ({lead_id})",
                        key=chave_caixa, disabled=todos, label_visibility="collapsed",
                    )
                    for coluna, (titulo, valor) in zip(colunas, valores.items()):
                        coluna.html(f'<span class="orion-celula">{celula_orion(titulo, valor)}</span>')
                if not todos:
                    if marcado:
                        selecionados.add(lead_id)
                    else:
                        selecionados.discard(lead_id)
    bloqueados = [lead for lead in atuais if lead["id"] not in elegiveis]
    if bloqueados:
        st.markdown("**Bloqueados para disparo**")
        tabela_orion("Leads bloqueados", [{
            **linha(l), "Motivo do bloqueio": MOTIVOS.get(motivos.get(l["id"]), "Elegibilidade não confirmada"),
            "Como resolver": ORIENTACOES.get(motivos.get(l["id"]), "Atualize a consulta e confirme a elegibilidade."),
        } for l in bloqueados], colunas=("Cliente", "Motivo do bloqueio", "Como resolver", *tuple(linha(bloqueados[0]))[1:]))
    st.session_state[f"{prefixo}_selecao"] = sorted(selecionados)
    ids = sorted(elegiveis if todos else selecionados)
    st.caption(f"{len(leads)} resultados · {len(elegiveis)} elegíveis · {len(ids)} selecionados")
    return ids


def _enviar_agendamento(
    empresa_id, ids, etapas, primeiro_envio_em=None, conexoes=None,
):
    token = gerar_token_central(
        usuario_id=st.session_state["usuario_id"], empresa_id=st.session_state["empresa_login_id"],
    )
    origem = os.getenv("ORION_FOLLOWUP_API_URL") or os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000")
    resultados = []
    for i in range(0, len(ids), 500):
        resposta = requests.post(
            origem.rstrip("/") + "/api/followup/manual/agendar",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "empresa_id": empresa_id,
                "leads": ids[i:i + 500],
                "conexoes": {
                    k: v for k, v in (conexoes or {}).items()
                    if k in ids[i:i + 500]
                },
                "etapas": etapas,
                "contato_autorizado": True,
                "primeiro_envio_em": primeiro_envio_em,
            },
            timeout=45,
        )
        if not resposta.ok:
            raise ValueError(resposta.json().get("detail", "O agendamento não foi aceito."))
        resultados.extend(resposta.json()["resultados"])
    return resultados


def _prever_agendamento(empresa_id, intervalos, primeiro_envio_em=None):
    token = gerar_token_central(usuario_id=st.session_state["usuario_id"], empresa_id=st.session_state["empresa_login_id"])
    origem = os.getenv("ORION_FOLLOWUP_API_URL") or os.getenv("ORION_API_INTERNA_URL", "http://127.0.0.1:8000")
    resposta = requests.post(
        origem.rstrip("/") + "/api/followup/manual/previsao",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "empresa_id": empresa_id,
            "intervalos": intervalos,
            "primeiro_envio_em": primeiro_envio_em,
        },
        timeout=15,
    )
    if not resposta.ok:
        detalhe = resposta.json().get("detail")
        raise ValueError(
            detalhe if isinstance(detalhe, str)
            else "Nao foi possivel validar o agendamento."
        )
    dados = resposta.json()
    fuso = ZoneInfo(dados["fuso"])
    return [(datetime.fromisoformat(horario).astimezone(fuso)).strftime("%d/%m/%Y %H:%M")
            for horario in dados["horarios"]]


def _ir_para(rascunho, etapa):
    rascunho["etapa"] = etapa
    if etapa == 0:
        rascunho["restaurar_filtros"] = True
    st.rerun()


def _clientes(config, acesso, rascunho, modelos_disponiveis):
    empresa_id = acesso["empresa_id"]
    try:
        leads = listar_leads_followup_manual(**acesso)
        opcoes = listar_opcoes_followup_manual(**acesso)
    except Exception:
        st.error("Não foi possível consultar os clientes desta empresa. Atualize a página e tente novamente.")
        return
    fuso = ZoneInfo(config["fuso_horario"] if config else "America/Sao_Paulo")
    prefixo = f"filtros_manual_{empresa_id}"
    if rascunho.pop("restaurar_filtros", False):
        for chave, valor in rascunho.get("filtros", {}).items():
            st.session_state.setdefault(chave, valor)
    filtrados = _filtros(leads, opcoes, prefixo, fuso)
    if not filtrados:
        st.info("0 resultados · 0 selecionados. Nenhum lead corresponde aos filtros.")
        return
    preselecionado = st.session_state.pop("followup_lead_selecionado", None)
    try:
        motivos = _consultar_elegibilidade(empresa_id, [lead["id"] for lead in filtrados])
    except (requests.RequestException, ValueError):
        st.error("Não foi possível confirmar a elegibilidade. A seleção está bloqueada.")
        motivos = {}
    antecipado = preselecionado[1] if preselecionado and preselecionado[0] == empresa_id else None
    ids = _selecionar(filtrados, motivos, prefixo, fuso, antecipado)
    if st.button("Avançar para mensagens", type="primary",
                 disabled=not ids or not config or not config["ativo"]):
        selecionados = set(ids)
        rascunho["clientes"] = {c["id"]: c["nome"] or c["telefone"] or "Cliente sem identificação"
                                for c in filtrados if c["id"] in selecionados}
        rascunho["filtros"] = {
            k: st.session_state[k] for k in st.session_state
            if k.startswith(prefixo + "_") and k != f"{prefixo}_limpar" and not k.startswith(f"{prefixo}_card_")
        }
        _ir_para(rascunho, 1)


def _texto_etapa_manual(rascunho, ativos, numero):
    modelo = rascunho.get("modelos", {}).get(numero)

    if modelo is None:
        return rascunho.get("personalizadas", {}).get(numero, "").strip()

    return ativos.get(modelo, {}).get("texto", "")


def _mensagens(rascunho, ativos, prefixo):
    st.caption(
        "Escolha um modelo cadastrado ou escreva "
        "uma mensagem personalizada para cada tentativa."
    )

    escolhas = rascunho.setdefault("modelos", {})
    personalizadas = rascunho.setdefault("personalizadas", {})

    quantidade = st.number_input(
        "Tentativas por cliente",
        1, 10, rascunho.get("quantidade", 1),
        key=f"{prefixo}_tentativas",
        help="Limite maximo de mensagens para cada cliente.",
    )

    rascunho["quantidade"] = int(quantidade)
    opcoes = list(ativos)
    bloqueado = False

    for numero in range(1, int(quantidade) + 1):
        with st.container(border=True):
            st.markdown(f"**Tentativa {numero}**")

            tipos = ["Modelo cadastrado", "Mensagem personalizada"]
            if not ativos:
                tipos = ["Mensagem personalizada"]

            anterior = escolhas.get(numero)

            indice = (
                1 if len(tipos) == 2
                and numero in escolhas
                and anterior is None
                else 0
            )

            tipo = st.radio(
                "Tipo de mensagem",
                tipos,
                index=indice,
                horizontal=True,
                key=f"{prefixo}_tipo_{numero}_{bool(ativos)}",
            )

            if tipo == "Modelo cadastrado":
                escolhas[numero] = st.selectbox(
                    "Modelo de mensagem",
                    opcoes,
                    format_func=lambda n: (
                        f"Modelo {n} - {ativos[n]['texto'][:42]}"
                    ),
                    index=(
                        opcoes.index(anterior)
                        if anterior in ativos
                        else min(numero - 1, len(opcoes) - 1)
                    ),
                    key=f"{prefixo}_modelo_{numero}_{tuple(opcoes)}",
                )

            else:
                escolhas[numero] = None

                personalizadas[numero] = st.text_area(
                    "Mensagem personalizada",
                    value=personalizadas.get(numero, ""),
                    max_chars=4000,
                    height=140,
                    key=f"{prefixo}_personalizada_{numero}",
                    placeholder="Escreva sua mensagem...",
                )

                st.caption(
                    f"{len(personalizadas[numero])} / 4000 caracteres"
                )

            mensagem = _texto_etapa_manual(
                rascunho, ativos, numero
            )

            if mensagem.strip():
                st.caption("Previa da mensagem")
                st.markdown(
                    '<div class="followup-previa">'
                    + escape(mensagem).replace(chr(10), "<br>")
                    + "</div>",
                    unsafe_allow_html=True,
                )
            else:
                bloqueado = True
                st.warning("Informe uma mensagem para esta tentativa.")

    _navegacao(
        rascunho, 0,
        "Avancar para agendamento", 2,
        bloqueado=bloqueado,
    )


def _navegacao(rascunho, anterior, rotulo, seguinte, *, bloqueado=False):
    a, b = st.columns(2)
    if a.button("Voltar"):
        _ir_para(rascunho, anterior)
    if b.button(rotulo, type="primary", disabled=bloqueado):
        _ir_para(rascunho, seguinte)


def _programacao(rascunho, ativos, prefixo, empresa_id, fuso):
    st.caption(f"A primeira espera começa na confirmação. As próximas começam após o envio anterior. Fuso da empresa: {fuso}.")
    zona = ZoneInfo(fuso)
    agora = datetime.now(zona)

    modos = [
        "Por intervalo",
        "Escolher data e horario",
    ]

    modo = st.radio(
        "Como deseja programar o primeiro disparo?",
        modos,
        index=modos.index(
            rascunho.get("modo_agendamento", modos[0])
        ),
        horizontal=True,
        key=f"{prefixo}_modo_agendamento",
    )

    rascunho["modo_agendamento"] = modo
    primeiro_envio_em = None

    if modo == modos[1]:
        sugestao = agora + timedelta(hours=3)
        anterior = rascunho.get("data_escolhida")

        if anterior:
            sugestao = datetime.fromisoformat(anterior).astimezone(zona)

        a, b = st.columns(2)

        data = a.date_input(
            "Data do primeiro disparo",
            value=max(sugestao.date(), agora.date()),
            min_value=agora.date(),
            format="DD/MM/YYYY",
            key=f"{prefixo}_data_primeiro_envio",
        )

        hora = b.time_input(
            "Horario do primeiro disparo",
            value=sugestao.time().replace(second=0, microsecond=0),
            step=60,
            key=f"{prefixo}_hora_primeiro_envio",
        )

        escolhido = datetime.combine(
            data, hora, tzinfo=zona
        )

        primeiro_envio_em = escolhido.isoformat()
        rascunho["data_escolhida"] = primeiro_envio_em

        st.caption(f"Fuso horario da empresa: {fuso}")

        if escolhido <= agora:
            st.warning("Escolha uma data e horario futuros.")

            _navegacao(
                rascunho, 1,
                "Avancar para revisao", 3,
                bloqueado=True,
            )
            return

    rascunho["primeiro_envio_em"] = primeiro_envio_em

    valores = rascunho.setdefault("intervalos", {})
    unidades = rascunho.setdefault("unidades", {})
    intervalos = []
    for numero in range(1, rascunho["quantidade"] + 1):
        if numero == 1 and primeiro_envio_em is not None:
            intervalos.append(1)
            continue

        modelo = rascunho["modelos"][numero]
        a, b = st.columns(2)
        unidade = b.selectbox(f"Unidade da tentativa {numero}", list(UNIDADES),
                              index=list(UNIDADES).index(unidades.get(numero, "Minutos")),
                              key=f"{prefixo}_unidade_{numero}")
        unidades[numero] = unidade
        chave = (numero, modelo, unidade)
        fator = UNIDADES[unidade]
        intervalo_padrao = (
            ativos[modelo]["intervalo_minutos"]
            if modelo in ativos else 180
        )
        padrao = max(1, intervalo_padrao // fator)
        valor = a.number_input(
            f"Espera da tentativa {numero}", 1, 43200 // fator, valores.get(chave, padrao),
            key=f"{prefixo}_intervalo_{numero}_{modelo}_{unidade}",
            help="O motor desloca o horário para a primeira janela permitida, se necessário.",
        )
        valores[chave] = int(valor)
        intervalos.append(int(valor) * fator)
    try:
        horarios = _prever_agendamento(
            empresa_id,
            intervalos,
            primeiro_envio_em,
        )
        if len(horarios) != len(intervalos):
            raise ValueError("Previsão incompleta.")
    except ValueError as erro:
        st.warning(str(erro))
        _navegacao(
            rascunho, 1,
            "Avancar para revisao", 3,
            bloqueado=True,
        )
        return
    except (requests.RequestException, KeyError):
        st.error("Não foi possível calcular os horários. Confira se o Follow-up está ativo e tente novamente.")
        _navegacao(rascunho, 1, "Avançar para revisão", 3, bloqueado=True)
        return
    rascunho.update(horarios=horarios, minutos=intervalos)
    tabela_orion("Horários previstos", [{"Tentativa": i, "Horário previsto": h} for i, h in enumerate(horarios, 1)])
    st.caption("A previsão pode mudar conforme o horário da confirmação e dos envios anteriores.")
    _navegacao(rascunho, 1, "Avançar para revisão", 3)


def _revisar(rascunho, ativos, prefixo, empresa_id):
    clientes = rascunho["clientes"]
    if recibo := rascunho.get("recibo"):
        total = sum(r["agendamento_id"] is not None for r in recibo)
        if total:
            st.success(f"{total} de {len(clientes)} sequências agendadas.")
        bloqueios = [{"Cliente": clientes[r["lead_id"]], "Motivo": MOTIVOS.get(r["situacao"], "Agendamento não concluído"),
                      "Como resolver": ORIENTACOES.get(r["situacao"], "Consulte o Histórico antes de tentar novamente.")}
                     for r in recibo if r["agendamento_id"] is None]
        if bloqueios:
            st.warning("Alguns clientes não puderam ser agendados.")
            tabela_orion("Bloqueios no agendamento", bloqueios)
        if st.button("Voltar à seleção"):
            rascunho.pop("recibo", None)
            _ir_para(rascunho, 0)
        return
    ids = sorted(clientes)
    quantidade = rascunho["quantidade"]
    st.write(f"**{len(ids)} clientes** · **{quantidade} tentativa(s) por cliente** · **até {len(ids) * quantidade} disparos**")
    with st.expander(f"Clientes selecionados ({len(ids)})", expanded=True):
        tabela_orion("Clientes selecionados", [{"Cliente": clientes[i]} for i in ids])
    etapas = []
    for numero, (minutos, horario) in enumerate(zip(rascunho["minutos"], rascunho["horarios"]), 1):
        modelo = rascunho["modelos"][numero]
        texto = _texto_etapa_manual(rascunho, ativos, numero)
        st.markdown(f"**Tentativa {numero} · prevista para {horario}**")
        st.markdown(f'<div class="followup-previa">{escape(texto).replace(chr(10), "<br>")}</div>', unsafe_allow_html=True)
        etapas.append({"modelo": modelo, "intervalo_minutos": minutos, "texto_confirmado": texto})
    st.caption("A programação é estimada. Respostas, atendimento humano e descadastramentos interrompem as próximas tentativas.")
    primeiro_envio_em = rascunho.get("primeiro_envio_em")

    confirmacao = sha256(
        json.dumps(
            [ids, etapas, primeiro_envio_em],
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]
    consentimento = st.checkbox(
        "Confirmo que os clientes selecionados têm relacionamento comercial e autorizaram o contato.",
        key=f"{prefixo}_consentimento_{confirmacao}",
    )
    a, b = st.columns(2)
    if a.button("Voltar"):
        _ir_para(rascunho, 2)
    if b.button("Iniciar Follow-up", type="primary", disabled=not consentimento):
        try:
            rascunho["recibo"] = _enviar_agendamento(
                empresa_id,
                ids,
                etapas,
                primeiro_envio_em,
            )
        except (requests.RequestException, ValueError):
            st.error("Não foi possível confirmar todas as sequências. Consulte o Histórico antes de tentar novamente.")
        else:
            st.rerun()


def render_manual(config, modelos, acesso):
    empresa_id = acesso["empresa_id"]
    usuario_id = st.session_state["usuario_id"]
    prefixo = f"manual_simples_{empresa_id}_{usuario_id}"

    st.subheader("Follow-up Manual")
    st.caption("Selecione os clientes, prepare a mensagem e programe o envio.")

    if recibo := st.session_state.pop(f"{prefixo}_resultado", None):
        total = sum(r["agendamento_id"] is not None for r in recibo)
        st.success(f"{total} de {len(recibo)} clientes agendados.")
        for r in recibo:
            if r["agendamento_id"] is None:
                st.warning(
                    f"Cliente #{r['lead_id']}: "
                    + MOTIVOS.get(r["situacao"], r["situacao"])
                )

    if not config or not config["ativo"]:
        st.info("O Follow-up precisa ser ativado pelo administrador.")
        return

    acesso_clientes = dict(acesso, usuario_id=usuario_id)
    fuso = ZoneInfo(config["fuso_horario"])

    try:
        leads = listar_leads_followup_manual(**acesso_clientes)
        opcoes = listar_opcoes_followup_manual(**acesso_clientes)
    except Exception:
        st.error("Nao foi possivel consultar os clientes.")
        return

    st.markdown("### 1. Selecionar clientes")

    a, b, c = st.columns(3)

    nome_busca = a.text_input(
        "Nome do cliente",
        placeholder="Buscar por nome...",
        key=f"{prefixo}_busca_nome",
    )

    telefone_busca = b.text_input(
        "Telefone",
        placeholder="DDD ou numero...",
        key=f"{prefixo}_busca_telefone",
    )

    vendedores = sorted({
        lead["vendedor"]
        for lead in leads if lead.get("vendedor")
    })

    if acesso["nivel"] in {"usuario", "vendedor"}:
        c.caption("Carteira comercial")
        c.write(", ".join(vendedores) or "Minha carteira")
        vendedor_busca = None
    else:
        vendedor_busca = c.selectbox(
            "Vendedor responsavel",
            [None, *vendedores],
            format_func=lambda v: v or "Todos os vendedores",
            key=f"{prefixo}_busca_vendedor",
        )

    nome_normalizado = _texto_normalizado(nome_busca.strip())
    telefone_normalizado = "".join(
        c for c in telefone_busca if c.isdecimal()
    )

    filtrados = [
        lead for lead in leads
        if nome_normalizado in _texto_normalizado(lead["nome"])
        and telefone_normalizado in "".join(
            c for c in (lead["telefone"] or "") if c.isdecimal()
        )
        and (
            vendedor_busca is None
            or lead["vendedor"] == vendedor_busca
        )
    ]

    with st.expander("Filtros avancados", expanded=False):
        filtrados = _filtros(
            filtrados, opcoes, f"{prefixo}_avancados", fuso
        )

    if not filtrados:
        st.info("Nenhum cliente encontrado.")
        return

    conexoes_escolhidas = {}

    try:
        conexoes_disponiveis = _consultar_conexoes_comerciais(
            empresa_id, [l["id"] for l in filtrados]
        )

        grupos = {}

        for lead in filtrados:
            dados = conexoes_disponiveis.get(lead["id"], {})
            opcoes_conexao = dados.get("conexoes", [])

            if len(opcoes_conexao) == 1:
                conexoes_escolhidas[lead["id"]] = opcoes_conexao[0]["id"]

            elif len(opcoes_conexao) > 1:
                responsavel = dados["responsavel_id"]

                if responsavel not in grupos:
                    grupos[responsavel] = {
                        "nome": lead.get("vendedor") or "Responsavel",
                        "opcoes": opcoes_conexao,
                        "leads": [],
                    }

                grupos[responsavel]["leads"].append(lead["id"])

        if grupos:
            st.markdown("**WhatsApp comercial**")

        for responsavel, grupo in grupos.items():
            nomes = {
                c["id"]: f"{c['nome']} (#{c['id']})"
                for c in grupo["opcoes"]
            }

            escolhido = st.selectbox(
                f"WhatsApp de {grupo['nome']}",
                [None, *nomes],
                format_func=lambda v: (
                    nomes[v] if v is not None
                    else "Selecionar WhatsApp"
                ),
                key=f"{prefixo}_conexao_{responsavel}",
            )

            if escolhido is not None:
                for lead_id in grupo["leads"]:
                    conexoes_escolhidas[lead_id] = escolhido

        motivos = _consultar_elegibilidade(
            empresa_id,
            [l["id"] for l in filtrados],
            conexoes_escolhidas,
        )

        for grupo in grupos.values():
            for lead_id in grupo["leads"]:
                if lead_id not in conexoes_escolhidas:
                    motivos[lead_id] = "selecionar_conexao_comercial"
    except (requests.RequestException, ValueError):
        st.error("Nao foi possivel validar os clientes.")
        return

    antecipado = st.session_state.pop(
        "followup_lead_selecionado", None
    )
    preselecionado = (
        antecipado[1]
        if antecipado and antecipado[0] == empresa_id
        else None
    )

    ids = _selecionar(
        filtrados, motivos, prefixo, fuso, preselecionado
    )

    st.divider()
    st.markdown("### 2. Mensagens")

    ativos = {
        m["numero_tentativa"]: m
        for m in modelos if m["ativo"] and m["texto"]
    }

    quantidade = st.number_input(
        "Tentativas por cliente",
        min_value=1, max_value=10, value=1,
        key=f"{prefixo}_quantidade",
    )

    etapas = []

    for numero in range(1, int(quantidade) + 1):
        with st.container(border=True):
            st.markdown(f"**Mensagem {numero}**")

            modelo = st.selectbox(
                "Escolher mensagem",
                [None, *ativos],
                format_func=lambda n: (
                    "Escrever mensagem personalizada"
                    if n is None
                    else f"Modelo {n} - {ativos[n]['texto'][:45]}"
                ),
                key=f"{prefixo}_modelo_{numero}",
            )

            if modelo is None:
                mensagem = st.text_area(
                    "Mensagem",
                    max_chars=4000,
                    height=110,
                    key=f"{prefixo}_texto_{numero}",
                    placeholder="Digite sua mensagem...",
                ).strip()
            else:
                mensagem = ativos[modelo]["texto"]
                st.write(mensagem)

            minutos = 1

            if numero > 1:
                a, b = st.columns(2)
                unidade = b.selectbox(
                    "Unidade",
                    list(UNIDADES),
                    index=2,
                    key=f"{prefixo}_unidade_{numero}",
                )
                fator = UNIDADES[unidade]
                espera = a.number_input(
                    "Espera apos o envio anterior",
                    min_value=1,
                    max_value=43200 // fator,
                    value=1,
                    key=f"{prefixo}_espera_{numero}_{unidade}",
                )
                minutos = int(espera) * fator

            etapas.append({
                "modelo": modelo,
                "intervalo_minutos": minutos,
                "texto_confirmado": mensagem,
            })

    st.divider()
    st.markdown("### 3. Programar envio")

    agora = datetime.now(fuso)
    sugestao = agora + timedelta(hours=3)

    a, b = st.columns(2)

    data = a.date_input(
        "Data do primeiro envio",
        value=sugestao.date(),
        min_value=agora.date(),
        format="DD/MM/YYYY",
        key=f"{prefixo}_data",
    )

    hora = b.time_input(
        "Horario do primeiro envio",
        value=sugestao.time().replace(second=0, microsecond=0),
        step=60,
        key=f"{prefixo}_hora",
    )

    escolhido = datetime.combine(data, hora, tzinfo=fuso)
    primeiro_envio = escolhido.isoformat()

    st.caption(f"Fuso horario: {config['fuso_horario']}")

    valido = escolhido > agora

    if not valido:
        st.warning("Escolha uma data e horario futuros.")

    st.divider()
    st.markdown("### Resumo do agendamento")

    a, b, c = st.columns(3)
    a.metric("Clientes", len(ids))
    b.metric("Tentativas", int(quantidade))
    c.metric("Total previsto", len(ids) * int(quantidade))

    st.write(
        f"Primeiro envio: {escolhido.strftime('%d/%m/%Y %H:%M')}"
    )
    st.caption(
        "Envio pelo WhatsApp comercial do responsavel. "
        "Respostas e descadastramentos interrompem a sequencia."
    )

    assinatura = sha256(
        json.dumps(
            [
                ids, etapas, primeiro_envio,
                {i: conexoes_escolhidas.get(i) for i in ids},
            ], sort_keys=True
        ).encode()
    ).hexdigest()[:16]

    consentimento = st.checkbox(
        "Confirmo que os clientes autorizaram o contato comercial.",
        key=f"{prefixo}_consentimento_{assinatura}",
    )

    pronto = (
        bool(ids)
        and valido
        and consentimento
        and all(e["texto_confirmado"].strip() for e in etapas)
    )

    if st.button(
        "Confirmar agendamento",
        type="primary",
        width="stretch",
        disabled=not pronto,
        key=f"{prefixo}_confirmar",
    ):
        try:
            _prever_agendamento(
                empresa_id,
                [e["intervalo_minutos"] for e in etapas],
                primeiro_envio,
            )

            resultado = _enviar_agendamento(
                empresa_id, ids, etapas, primeiro_envio,
                {i: conexoes_escolhidas[i] for i in ids
                 if i in conexoes_escolhidas},
            )

        except ValueError as erro:
            st.warning(str(erro))
        except requests.RequestException:
            st.error(
                "Nao foi possivel confirmar o agendamento. "
                "Consulte o historico antes de tentar novamente."
            )
        else:
            st.session_state[f"{prefixo}_resultado"] = resultado
            st.rerun()
