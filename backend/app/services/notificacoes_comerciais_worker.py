"""Processador separado. Execute com python -m app.services.notificacoes_comerciais_worker."""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import func, text

from app.database.database import SessionLocal
from app.models.models import ConexaoCanal
from app.models.notificacoes_comerciais import NotificacaoComercial as Notificacao, TentativaNotificacaoComercial as Tentativa
from app.services.central_whatsapp_ack import PRIORIDADE, bloquear_correlacao_ack
from app.services.followup_conexoes_waha import localizar_conexao_waha
from app.services.followup_ids_waha import extrair_id_resposta_waha
from app.services.notificacoes_comerciais import obter_configuracao, obter_destinatario_notificacao, permite_nova_lead
from app.services.waha_destino import ConfiguracaoWahaInvalida, resolver_waha


MAX_TENTATIVAS = 3
EXPIRACAO = timedelta(minutes=2)


def agora():
    return datetime.now(timezone.utc)


def reservar(db):
    item = db.query(Notificacao).filter(
        Notificacao.estado == "pendente", Notificacao.disponivel_em <= agora(),
    ).order_by(Notificacao.disponivel_em, Notificacao.id).with_for_update(skip_locked=True).first()
    if item is None:
        return None
    config = obter_configuracao(db, item.empresa_id)
    if item.tipo == "nova_lead" and not permite_nova_lead(config, item.temperatura, item.criado_em):
        item.estado, item.motivo = "cancelada", "preferencia_alterada"
        return None
    conexao = db.query(ConexaoCanal.id).filter_by(
        id=item.conexao_id, empresa_id=item.empresa_id, sessao_waha=item.sessao,
        ativo=True, operacao_suspensa=False, pareamento_waha_pendente=False,
        canal="whatsapp", provedor="waha",
    ).one_or_none()
    destinatario = obter_destinatario_notificacao(config, item.empresa_id)
    if not conexao or not destinatario:
        item.estado = "falha"
        item.motivo = "conexao_indisponivel" if not conexao else "destinatario_indisponivel"
        return None
    try:
        rota = resolver_waha(item.sessao)
    except ConfiguracaoWahaInvalida:
        item.estado, item.motivo = "falha", "rota_waha_invalida"
        return None
    numero = (db.query(func.max(Tentativa.numero)).filter_by(notificacao_id=item.id).scalar() or 0) + 1
    tentativa = Tentativa(notificacao_id=item.id, numero=numero, destinatario=destinatario, iniciada_em=agora())
    db.add(tentativa)
    item.estado, item.iniciado_em, item.destinatario = "enviando", tentativa.iniciada_em, destinatario
    db.flush()
    return item.id, tentativa.id, item.empresa_id, item.sessao, rota, destinatario, item.texto


def transportar(rota, destinatario, mensagem, post=None):
    post = post or requests.post
    try:
        resposta = post(
            f"{rota.origem}/api/sendText", headers=rota.headers,
            json={"session": rota.sessao, "chatId": destinatario, "text": mensagem},
            timeout=(4, 15), allow_redirects=False,
        )
    except requests.ConnectTimeout:
        return "repetir", "timeout_conexao", None, None
    except requests.RequestException:
        return "inconclusiva", "transporte_inconclusivo", None, None
    http = resposta.status_code
    if http == 429:
        return "repetir", "limite_waha", http, None
    if http == 408:
        return "inconclusiva", "resultado_http_inconclusivo", http, None
    if 400 <= http < 500:
        return "falha", "rejeicao_http", http, None
    if not 200 <= http < 300:
        return "inconclusiva", "resultado_http_inconclusivo", http, None
    try:
        id_waha = extrair_id_resposta_waha(resposta.json())
    except ValueError:
        id_waha = None
    return "aceita", "http_aceito", http, id_waha if id_waha and len(id_waha) <= 180 else None


def _atualizar_ack(item, ack):
    if PRIORIDADE[ack] <= PRIORIDADE.get(item.ack, 0):
        return
    item.ack = ack
    if ack >= 2:
        item.estado = "entregue"
        item.entregue_em = item.entregue_em or agora()
    elif ack == -1:
        item.estado, item.motivo = "falha", "erro_confirmado_waha"
    else:
        item.estado = "aceita"


def aplicar_ack_notificacao(db, evento):
    # O chamador já validou a assinatura, o evento e adquiriu o lock de correlação.
    payload = evento["payload"]
    sessao = evento["session"]
    conexao, _ = localizar_conexao_waha(db, sessao)
    if conexao is None:
        return
    id_waha = extrair_id_resposta_waha(payload, aceitar_aliases=not conexao.sofia_institucional)
    item = db.query(Notificacao).filter_by(
        empresa_id=conexao.empresa_id, conexao_id=conexao.id, sessao=sessao, waha_id=id_waha,
    ).with_for_update().one_or_none() if id_waha else None
    if item is not None:
        _atualizar_ack(item, payload["ack"])


def finalizar(db, reserva, resultado):
    item_id, tentativa_id, empresa_id, sessao = reserva[:4]
    estado, motivo, http, id_waha = resultado
    if id_waha:
        bloquear_correlacao_ack(db, empresa_id, sessao, id_waha)
    item = db.query(Notificacao).filter_by(id=item_id, empresa_id=empresa_id).with_for_update().one()
    tentativa = db.query(Tentativa).filter_by(id=tentativa_id, notificacao_id=item.id).one()
    tentativa.finalizada_em = agora()
    tentativa.http_status, tentativa.waha_id, tentativa.resultado = http, id_waha, motivo
    item.motivo = motivo
    if estado == "repetir":
        if item.estado == "enviando" and tentativa.numero < MAX_TENTATIVAS:
            item.estado = "pendente"
            item.disponivel_em = agora() + timedelta(seconds=30 * tentativa.numero)
        elif item.estado == "enviando":
            item.estado = "falha"
        return
    item.estado = estado
    if id_waha:
        item.waha_id = id_waha
        # Um ACK autenticado pode chegar antes da resposta HTTP do sendText.
        ack = db.execute(text("""
            SELECT ack FROM central_ack_pendente
             WHERE empresa_id=:empresa AND conexao_id=:conexao AND sessao=:sessao
               AND mensagem_waha=:id_waha AND NOT congelado
        """), dict(empresa=empresa_id, conexao=item.conexao_id, sessao=sessao, id_waha=id_waha)).scalar()
        if ack in PRIORIDADE:
            _atualizar_ack(item, ack)


def recuperar_interrompidas(db):
    vencidas = db.query(Notificacao).filter(
        Notificacao.estado == "enviando", Notificacao.iniciado_em < agora() - EXPIRACAO,
    ).order_by(Notificacao.id).limit(100).with_for_update(skip_locked=True).all()
    for item in vencidas:
        item.estado, item.motivo = "inconclusiva", "processamento_interrompido"
        tentativa = db.query(Tentativa).filter_by(notificacao_id=item.id, finalizada_em=None).one()
        tentativa.finalizada_em, tentativa.resultado = agora(), item.motivo


def executar_ciclo(fabrica=SessionLocal, transporte=transportar):
    with fabrica() as db, db.begin():
        recuperar_interrompidas(db)
        reserva = reservar(db)
    if reserva:
        resultado = transporte(*reserva[4:])
        with fabrica() as db, db.begin():
            finalizar(db, reserva, resultado)
    return reserva is not None


def main():
    if os.getenv("ORION_NOTIFICACOES_WORKER_ATIVO") != "1":
        raise SystemExit("Notificações desativadas: ORION_NOTIFICACOES_WORKER_ATIVO")
    while True:
        try:
            if executar_ciclo():
                continue
        except Exception:
            logging.getLogger(__name__).error("Falha no ciclo da fila de notificações")
        time.sleep(2)


if __name__ == "__main__":
    main()
