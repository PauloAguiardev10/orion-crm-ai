import requests
from sqlalchemy import func

from app.models.models import ConexaoCanal, Conversa, Mensagem
from app.services.central_whatsapp_identidade import enriquecer_conversa_waha, localizar_conversa_comercial_waha
from app.services.central_whatsapp_midia import (
    FORMATOS, ErroHTTPArquivoWaha, baixar_midia_waha, caminho_midia, guardar_midia,
)
from app.services.mensagem_service import registrar_mensagem
from app.services.followup_vinculo_conversa_waha import localizar_conversa_entrada_waha
from app.services.waha_identificadores import data_mensagem_waha


FALHA_TEMPORARIA_MIDIA = "arquivo_temporariamente_indisponivel"


def registrar_midia_recebida(db, *, empresa_id, conexao_id, sessao, chat_id, mensagem_id, payload, identidade=None):
    # Serializa a criação da primeira conversa de mídia nesta conexão.
    conexao = db.query(ConexaoCanal).filter_by(
        id=conexao_id, empresa_id=empresa_id, sessao_waha=sessao,
        canal="whatsapp", provedor="waha", ativo=True,
    ).with_for_update().one_or_none()
    if conexao is None or conexao.operacao_suspensa:
        return "conexao_indisponivel"

    if identidade is not None and conexao.gerenciada_crm and not conexao.sofia_institucional:
        conversa = localizar_conversa_comercial_waha(db, conexao, chat_id, identidade)
    else:
        identidade = None
        conversa = localizar_conversa_entrada_waha(
            db, empresa_id=empresa_id, conexao_id=conexao.id, chat_id=chat_id,
        )
    if conversa is None:
        dados_internos = payload.get("_data")
        nome = payload.get("pushName") or (
            dados_internos.get("notifyName") if isinstance(dados_internos, dict) else None
        )
        conversa = Conversa(
            empresa_id=empresa_id, conexao_canal_id=conexao.id,
            especialista_id=conexao.especialista_id,
            canal="whatsapp", identificador=chat_id, etapa="inicio",
            nome=identidade.nome if identidade is not None else (
                nome.strip()[:150] if isinstance(nome, str) and nome.strip() else None
            ),
            telefone=identidade.telefone if identidade is not None else (
                chat_id.split("@", 1)[0] if chat_id.endswith("@c.us") else None
            ),
        )
        db.add(conversa)
        db.flush()
    if identidade is not None:
        enriquecer_conversa_waha(conversa, identidade)
    legenda = payload.get("body")
    registro, criado = registrar_mensagem(
        db, empresa_id=empresa_id, conversa_id=conversa.id, remetente="cliente", from_me=False,
        cliente_id=conversa.cliente_id, mensagem_id_externo=mensagem_id,
        conexao_canal_id=conexao.id, sessao_waha=sessao,
        texto=legenda[:4096] if isinstance(legenda, str) else "",
        criado_em=data_mensagem_waha(payload),
    )
    if registro.remetente not in ("cliente", "historico", "historico_recuperado") or registro.from_me is not False:
        return "id_mensagem_em_conflito"
    if criado:
        registro.conexao_canal_id = conexao.id
        registro.sessao_waha = sessao
        if registro.tipo != "excluida":
            registro.tipo = "midia"
        conversa.atualizado_em = func.now()
    registro_id = registro.id
    permitir_retentativa = conexao.noweb_simplificado
    db.commit()
    registro = db.query(Mensagem).filter_by(
        id=registro_id, empresa_id=empresa_id, conexao_canal_id=conexao_id, sessao_waha=sessao,
    ).with_for_update().populate_existing().one_or_none()
    if registro is None:
        return "arquivo_indisponivel"
    motivo = anexar_midia_waha(db, registro=registro, empresa_id=empresa_id,
                              sessao=sessao, mensagem_id=mensagem_id, payload=payload,
                              permitir_retentativa=permitir_retentativa)
    db.commit()
    return motivo


def anexar_midia_waha(db, *, registro, empresa_id, sessao, mensagem_id, payload, permitir_retentativa=False):
    from app.services.central_whatsapp_eventos_mensagem import aplicar_eventos_pendentes

    aplicar_eventos_pendentes(db, registro, mensagem_id)
    if registro.tipo == "excluida":
        return "mensagem_excluida"
    if registro.midia_url:
        return "midia_duplicada"
    midia = payload.get("media")
    if not isinstance(midia, dict) or not isinstance(midia.get("url"), str):
        return "arquivo_indisponivel"
    try:
        nome, mime, dados = baixar_midia_waha(midia, sessao=sessao, mensagem_id=mensagem_id)
    except ErroHTTPArquivoWaha as erro:
        if permitir_retentativa and erro.status in (408, 429, 500, 502, 503, 504):
            return FALHA_TEMPORARIA_MIDIA
        return "arquivo_indisponivel"
    except requests.exceptions.SSLError:
        return "arquivo_indisponivel"
    except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError):
        return FALHA_TEMPORARIA_MIDIA if permitir_retentativa else "arquivo_indisponivel"
    except (OSError, ValueError, requests.RequestException):
        return "arquivo_indisponivel"
    caminho = None
    try:
        registro.midia_url = guardar_midia(empresa_id, nome, dados)
        caminho, _ = caminho_midia(empresa_id, registro.midia_url)
        registro.midia_tipo = mime
        registro.tipo = FORMATOS[mime][0]
    except (OSError, ValueError):
        return "arquivo_indisponivel"
    try:
        db.flush()
    except Exception:
        if caminho is not None:
            caminho.unlink(missing_ok=True)
        raise
    return "midia_registrada"
