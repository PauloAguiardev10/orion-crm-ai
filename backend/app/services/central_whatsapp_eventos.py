"""Invalidacoes da Central, calculadas somente sobre dados visiveis ao usuario."""

import asyncio
import json

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder

from app.database.database import SessionLocal
from app.services.central_whatsapp_consultas import listar_conversas, listar_estados_paginados, listar_historico
from app.services.followup_identidade_api import identificar_usuario_api


def snapshot(token, empresa_id, conversa_id, autorizar, intervalo=None, conexao_id=None):
    with SessionLocal() as db:
        identidade, _ = identificar_usuario_api(db, token=token)
        if identidade is None:
            raise HTTPException(401)
        identidade = autorizar(autorizar_leitura=identidade, empresa_id=empresa_id, db=db)
        lista = listar_conversas(db, identidade=identidade, limite=100, deslocamento=0,
                                  conexao_id=conexao_id, fixar_conversa_id=conversa_id)
        conversa_no_escopo = conversa_id is not None and (
            conexao_id is None or any(conversa["id"] == conversa_id for conversa in lista)
        )
        mensagens = listar_historico(
            db, identidade=identidade, conversa_id=conversa_id, limite=100, deslocamento=0,
        ) if conversa_no_escopo else None
        dados = {"conversas": lista, "mensagens": mensagens}
        if intervalo is not None:
            dados["estados_paginados"] = listar_estados_paginados(
                db, identidade=identidade, conversa_id=conversa_id,
                primeira_id=intervalo[0], ultima_id=intervalo[1],
            ) if mensagens is not None else []
        return jsonable_encoder(dados)


def delta(anterior, atual):
    if atual is None:
        return None
    anterior = anterior or []
    existentes = {item["id"]: item for item in anterior}
    ids = [item["id"] for item in atual]
    conjunto = set(ids)
    return {
        "ordem": ids,
        "alteradas": [item for item in atual if existentes.get(item["id"]) != item],
        "removidas": [item["id"] for item in anterior if item["id"] not in conjunto],
    }


async def transmitir(request, token, empresa_id, conversa_id, autorizar, anterior, intervalo=None, conexao_id=None):
    yield "event: dados\ndata: " + json.dumps({k: delta(None, v) for k, v in anterior.items()}) + "\n\n"
    for _ in range(100):
        await asyncio.sleep(3)
        if await request.is_disconnected():
            return
        try:
            atual = await run_in_threadpool(snapshot, token, empresa_id, conversa_id, autorizar, intervalo, conexao_id)
        except HTTPException:
            yield "event: sessao\ndata: {}\n\n"
            return
        diferencas = {k: delta(anterior[k], v) for k, v in atual.items() if v != anterior[k]}
        anterior = atual
        if diferencas:
            yield "event: dados\ndata: " + json.dumps(diferencas) + "\n\n"
        else:
            yield ": orion\n\n"
