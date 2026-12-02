import json

from sqlalchemy import func, or_, text, update

from app.models.models import Conversa, Mensagem
from app.services.estados_mensagem import (
    STATUS_ENVIO_CONFIRMADO_HTTP as ACEITA,
    STATUS_ENVIO_ENVIADA_WAHA as ENVIADA,
    STATUS_ENVIO_ENTREGUE_WAHA as ENTREGUE,
    STATUS_ENVIO_ERRO_WAHA as ERRO,
    STATUS_ENVIO_LIDA_WAHA as LIDA,
    STATUS_ENVIO_INCONCLUSIVO as INCONCLUSIVO,
)
from app.services.followup_conexoes_waha import localizar_conexao_waha
from app.services.followup_ids_waha import extrair_id_resposta_waha
from app.services.waha_identificadores import aliases_chat, aliases_mensagem, chat_no_id_mensagem, id_individual_waha, ids_waha_no_chat


ACKS = {
    -1: ("ERROR", ERRO, (ACEITA, ENVIADA, INCONCLUSIVO)),
    1: ("SERVER", ENVIADA, (ACEITA, INCONCLUSIVO)),
    2: ("DEVICE", ENTREGUE, (ACEITA, ENVIADA, ERRO, INCONCLUSIVO)),
    3: ("READ", LIDA, (ACEITA, ENVIADA, ENTREGUE, ERRO, INCONCLUSIVO)),
    4: ("PLAYED", LIDA, (ACEITA, ENVIADA, ENTREGUE, ERRO, INCONCLUSIVO)),
}

PRIORIDADE = {1: 1, -1: 2, 2: 3, 3: 4, 4: 5}


def bloquear_correlacao_ack(db, empresa_id, sessao, mensagem_id):
    chave = json.dumps([empresa_id, sessao, id_individual_waha(mensagem_id) or mensagem_id], ensure_ascii=True)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:chave, 0))"), {"chave": chave})


def aplicar_ack_pendente(db, empresa_id, sessao, mensagem_id):
    conexao, _ = localizar_conexao_waha(db, sessao)
    if conexao is None or conexao.empresa_id != empresa_id:
        return
    chats = db.query(Conversa.identificador).join(Mensagem, Mensagem.conversa_id == Conversa.id).filter(
        Conversa.empresa_id == empresa_id, Conversa.conexao_canal_id == conexao.id,
        Mensagem.empresa_id == empresa_id, Mensagem.sessao_waha == sessao,
        Mensagem.mensagem_id_waha == mensagem_id, Mensagem.from_me.is_(True),
    ).distinct().limit(2).all()
    if len(chats) != 1:
        return
    chat_no_id = chat_no_id_mensagem(mensagem_id, True)
    aliases = aliases_chat(chats[0][0]) + (aliases_chat(chat_no_id) if chat_no_id else ())
    ids = list(ids_waha_no_chat(mensagem_id, aliases, saida=True))
    parametros = {"empresa": empresa_id, "conexao": conexao.id, "sessao": sessao, "mensagens": ids}
    acks = db.execute(text("""
        DELETE FROM central_ack_pendente WHERE empresa_id = :empresa AND conexao_id = :conexao
          AND sessao = :sessao AND mensagem_waha = ANY(:mensagens) AND NOT congelado
        RETURNING ack
    """), parametros).scalars().all()
    if acks:
        _aplicar_ack(db, conexao, mensagem_id, max(acks, key=PRIORIDADE.__getitem__))


def registrar_ack_waha(db, evento):
    dados, sessao = evento.get("payload"), evento.get("session")
    if not isinstance(dados, dict) or dados.get("fromMe") is not True:
        return "ack_invalido"
    if not isinstance(sessao, str) or not sessao.strip() or len(sessao) > 120:
        return "sessao_invalida"
    ack = dados.get("ack")
    if type(ack) is not int or ack not in ACKS:
        return "ack_sem_transicao"
    nome, _, _ = ACKS[ack]
    if dados.get("ackName") not in (None, nome):
        return "ack_invalido"
    conexao, motivo = localizar_conexao_waha(db, sessao)
    if conexao is None:
        return motivo
    mensagem_id = extrair_id_resposta_waha(dados, aceitar_aliases=not conexao.sofia_institucional)
    if not mensagem_id or len(mensagem_id) > 180 or chat_no_id_mensagem(mensagem_id, False):
        return "ack_invalido"

    if conexao.pareamento_waha_pendente:
        return "conexao_waha_suspensa"
    bloquear_correlacao_ack(db, conexao.empresa_id, conexao.sessao_waha, mensagem_id)
    return _aplicar_ack(db, conexao, mensagem_id, ack, guardar=True)


def _aplicar_ack(db, conexao, mensagem_id, ack, *, guardar=False):
    _, destino, anteriores = ACKS[ack]
    conversa_autorizada = db.query(Conversa.id).filter(
        Conversa.id == Mensagem.conversa_id,
        Conversa.empresa_id == conexao.empresa_id,
        Conversa.canal == "whatsapp",
        Conversa.conexao_canal_id == conexao.id,
    )
    chat = chat_no_id_mensagem(mensagem_id, True)
    correspondencia = Mensagem.mensagem_id_waha.in_(aliases_mensagem(mensagem_id))
    if chat:
        correspondencia = or_(correspondencia, (
            Mensagem.mensagem_id_waha == id_individual_waha(mensagem_id)
        ) & conversa_autorizada.filter(Conversa.identificador.in_(aliases_chat(chat))).exists())
    if chat is None and id_individual_waha(mensagem_id) == mensagem_id:
        correspondencia = or_(correspondencia, Mensagem.mensagem_id_waha.bool_op("~")(
            r"^true_[^_]+@[^_]+_",
        ) & (func.regexp_replace(
            Mensagem.mensagem_id_waha, r"^true_[^_]+_", "",
        ) == mensagem_id))
    escopo = (
        Mensagem.empresa_id == conexao.empresa_id,
        Mensagem.sessao_waha == conexao.sessao_waha,
        correspondencia,
        Mensagem.from_me.is_(True),
        Mensagem.central_eventos["duplicada_de"].as_string().is_(None),
        or_(Mensagem.conexao_canal_id.is_(None), Mensagem.conexao_canal_id == conexao.id),
        conversa_autorizada.exists(),
    )
    candidatas = db.query(Mensagem.id, Mensagem.status_envio, Mensagem.conversa_id, Mensagem.remetente).filter(
        *escopo,
    ).limit(3).all()
    if len(candidatas) == 2 and candidatas[0].conversa_id == candidatas[1].conversa_id:
        origens = {item.remetente for item in candidatas}
        if "humano" in origens and origens.intersection({"historico", "aplicativo", "humano_whatsapp"}):
            candidatas = [item for item in candidatas if item.remetente == "humano"]
    if guardar and (not candidatas or len(candidatas) == 1 and candidatas[0].status_envio is None
                    and candidatas[0].remetente != "humano_whatsapp"):
        # A retenção evita crescimento indefinido com ACKs de saídas externas.
        db.execute(text("""
            DELETE FROM central_ack_pendente
            WHERE empresa_id = :empresa AND conexao_id = :conexao AND sessao = :sessao
              AND NOT congelado AND registrado_em < now() - interval '7 days'
        """), {"empresa": conexao.empresa_id, "conexao": conexao.id, "sessao": conexao.sessao_waha})
        db.execute(text("""
            INSERT INTO central_ack_pendente (empresa_id, conexao_id, sessao, mensagem_waha, ack)
            VALUES (:empresa, :conexao, :sessao, :mensagem, :ack)
            ON CONFLICT (empresa_id, sessao, mensagem_waha) DO UPDATE
                SET ack = EXCLUDED.ack, registrado_em = now()
            WHERE central_ack_pendente.conexao_id = EXCLUDED.conexao_id
              AND NOT central_ack_pendente.congelado
              AND (CASE central_ack_pendente.ack WHEN 1 THEN 1 WHEN -1 THEN 2
                        WHEN 2 THEN 3 WHEN 3 THEN 4 ELSE 5 END) < :prioridade
        """), {"empresa": conexao.empresa_id, "conexao": conexao.id, "sessao": conexao.sessao_waha,
               "mensagem": mensagem_id, "ack": ack, "prioridade": PRIORIDADE[ack]})
        return "ack_pendente"
    if len(candidatas) != 1:
        return "ack_sem_mensagem_univoca"
    resultado = db.execute(
        update(Mensagem).where(
            Mensagem.id == candidatas[0].id, *escopo,
            or_(Mensagem.status_envio.in_(anteriores),
                Mensagem.status_envio.is_(None) & (Mensagem.remetente == "humano_whatsapp")),
        ).values(status_envio=destino).execution_options(synchronize_session=False)
    )
    return "ack_registrado" if resultado.rowcount == 1 else "ack_sem_transicao"
