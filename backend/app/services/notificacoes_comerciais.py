import os
import re
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert

from app.models.models import ConexaoCanal, EmpresaAtendimentoConfig, Mensagem
from app.models.notificacoes_comerciais import NotificacaoComercial


TEMPERATURAS = {"fria", "morna", "quente"}


def obter_configuracao(db, empresa_id):
    return db.query(EmpresaAtendimentoConfig).filter_by(empresa_id=empresa_id).one_or_none()


def obter_destinatario_notificacao(config, empresa_id):
    if config is not None and config.empresa_id != empresa_id:
        return None
    valor = (config.whatsapp_notificacao or "").strip() if config else ""
    if not valor:
        if empresa_id == 1 and not (config and config.notificacao_destino_personalizado):
            lid = (os.getenv("LUCIANO_WHATSAPP_LID") or "").strip()
            if re.fullmatch(r"[1-9][0-9]{0,29}@lid", lid):
                return lid
        return None
    if re.fullmatch(r"[1-9][0-9]{0,29}@lid", valor):
        return valor
    if not re.fullmatch(r"[+0-9(). -]+(?:@c\.us)?", valor):
        return None
    numero = re.sub(r"\D", "", valor.removesuffix("@c.us"))
    return f"{numero}@c.us" if re.fullmatch(r"[1-9][0-9]{7,14}", numero) else None


def modo_permite(config, temperatura):
    if not config:
        return False
    if config.notificacao_leads_modo == "todas":
        return True
    return (
        config.notificacao_leads_modo == "temperaturas"
        and temperatura in TEMPERATURAS
        and temperatura in (config.notificacao_leads_temperaturas or [])
    )


def _utc(valor):
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def permite_nova_lead(config, temperatura, criado_em):
    return (
        modo_permite(config, temperatura)
        and config.notificacao_leads_ativada_em is not None
        and criado_em is not None
        and _utc(criado_em) >= _utc(config.notificacao_leads_ativada_em)
    )


def _texto_nova_lead(db, lead, conversa, nome_empresa, classificacao):
    def campo(valor):
        return str(valor).strip() if valor and str(valor).strip() else "Não informado"

    temperatura = classificacao["temperatura"].capitalize() if classificacao else "Ainda não qualificada"
    inicial = db.query(Mensagem.texto).filter_by(
        empresa_id=lead.empresa_id, conversa_id=conversa.id, remetente="cliente", from_me=False,
    ).order_by(Mensagem.id).limit(1).scalar()
    pontuacao = classificacao.get("score") if classificacao else None
    atendedor = lead.responsavel if lead.responsavel and lead.responsavel != "Não atribuído" else "Sofia IA"
    linhas = [
        f"🔔 NOVA LEAD — {nome_empresa}", "",
        f"Nome: {campo(conversa.nome)}", f"WhatsApp: {campo(conversa.telefone)}",
        f"Canal: {campo(lead.origem or conversa.canal)}", f"Temperatura: {temperatura}",
    ]
    if pontuacao is not None:
        linhas.append(f"Pontuação: {pontuacao}")
    linhas.extend([
        f"Status: {campo(lead.status)}", f"Atendimento: {atendedor}", "",
        f"Mensagem recebida: {campo(inicial)}", "", "Powered by Orion Systems",
    ])
    return "\n".join(linhas)


def enfileirar_notificacoes(
    db, *, lead, conversa, conexao_id, sessao, mensagem_id, nome_empresa,
    classificacao=None, obrigatoria=None,
):
    if lead is None or not sessao or conexao_id is None:
        return
    empresa_id = lead.empresa_id
    if conversa.empresa_id != empresa_id:
        return
    conexao = db.query(ConexaoCanal.id).filter_by(
        id=conexao_id, empresa_id=empresa_id, sessao_waha=sessao,
        ativo=True, operacao_suspensa=False, canal="whatsapp", provedor="waha",
    ).one_or_none()
    if conexao is None:
        return

    config = obter_configuracao(db, empresa_id)
    comum = dict(empresa_id=empresa_id, lead_id=lead.id, conexao_id=conexao_id, sessao=sessao)

    def inserir(**campos):
        db.execute(insert(NotificacaoComercial).values(**comum, **campos)
                   .on_conflict_do_nothing(index_elements=["empresa_id", "chave"]))

    if obrigatoria:
        tipo, texto = obrigatoria
        inserir(tipo=tipo, texto=texto, chave=f"{tipo}:{mensagem_id}")

    temperatura = classificacao["temperatura"] if classificacao else None
    if not permite_nova_lead(config, temperatura, lead.criado_em):
        return

    # As duas categorias têm objetivos distintos. Um alerta opcional já registrado permanece único.
    inserir(tipo="nova_lead", chave=f"nova_lead:{lead.id}", temperatura=temperatura,
            texto=_texto_nova_lead(db, lead, conversa, nome_empresa, classificacao))
