import streamlit as st

from services.empresa_atendimento_service import carregar_empresa_atendimento_config, salvar_notificacoes_empresa


TEMPERATURAS = {"fria": "Fria", "morna": "Morna", "quente": "Quente"}
CORES_TEMPERATURAS = {"fria": "blue", "morna": "yellow", "quente": "red"}
MODOS = {"todas": "Todas as leads", "temperaturas": "Temperaturas selecionadas"}


def render_campos_notificacoes(config, empresa_id, contexto):
    chave = f"{contexto}_notificacoes_{empresa_id}"
    coluna_responsavel, coluna_email = st.columns(2)
    responsavel = coluna_responsavel.text_input(
        "Responsável pelas leads", value=config.get("responsavel_leads") or "",
        key=f"{chave}_responsavel",
    )
    email = coluna_email.text_input(
        "E-mail para notificações", value=config.get("email_notificacao") or "",
        key=f"{chave}_email",
    )
    whatsapp = st.text_input(
        "WhatsApp para notificações", value=config.get("whatsapp_notificacao") or "",
        placeholder="DDI + DDD + número", key=f"{chave}_destinatario",
        help="O mesmo destinatário recebe os alertas de novas leads e os encaminhamentos comerciais.",
    )
    modo_atual = config.get("notificacao_leads_modo", "desativado")
    ativo = st.toggle("Notificar novas leads", value=modo_atual != "desativado", key=f"{chave}_ativo")
    modo, temperaturas = "desativado", []
    if ativo:
        modo = st.radio(
            "Quais leads notificar?", tuple(MODOS), format_func=MODOS.__getitem__,
            index=int(modo_atual == "temperaturas"), horizontal=True, key=f"{chave}_modo",
        )
        if modo == "todas":
            st.caption("Todas inclui leads ainda não qualificadas. O alerta sai quando a lead entra no CRM, mesmo se ela enviar apenas “Oi”.")
        else:
            selecionadas = config.get("notificacao_leads_temperaturas") or []
            st.markdown("**Temperaturas**")
            for coluna, (temperatura, rotulo) in zip(st.columns(3), TEMPERATURAS.items()):
                cor = CORES_TEMPERATURAS[temperatura]
                if coluna.checkbox(
                    f":{cor}[●] {rotulo}", value=temperatura in selecionadas,
                    key=f"{chave}_temperatura_{temperatura}",
                ):
                    temperaturas.append(temperatura)
            rotulos = [TEMPERATURAS[temperatura] for temperatura in temperaturas]
            if rotulos:
                preferencia = " ou ".join((", ".join(rotulos[:-1]), rotulos[-1])) if len(rotulos) > 1 else rotulos[0]
                st.caption(f"O alerta sai quando a lead recebe a classificação **{preferencia}**.")
            else:
                st.caption("Selecione ao menos uma temperatura para receber alertas nesse modo.")
    else:
        st.caption("Os alertas opcionais de novas leads estão desativados.")
    st.caption("Os alertas obrigatórios de encaminhamento comercial e de pedido de atendimento humano permanecem ativos.")
    return dict(
        responsavel_leads=responsavel.strip(), email_notificacao=email.strip(),
        whatsapp_notificacao=whatsapp, modo=modo, temperaturas=temperaturas,
    )


def render_notificacoes_empresa(empresa_id, empresa_login_id):
    config = carregar_empresa_atendimento_config(empresa_id) or {}
    with st.expander("Notificações comerciais por WhatsApp"):
        valores = render_campos_notificacoes(config, empresa_id, "configuracoes")
        if st.button("Salvar notificações", key=f"notificacoes_salvar_{empresa_id}"):
            try:
                salvar_notificacoes_empresa(empresa_id, st.session_state.get("nivel"), empresa_login_id, **valores)
            except (ValueError, PermissionError) as erro:
                st.error(str(erro))
            else:
                st.success("Configuração de notificações salva.")
