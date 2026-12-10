from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.models.models import Empresa, FollowupConfiguracao, FollowupModeloMensagem
from app.services.followup_dependencia_api import exigir_usuario_api, obter_db_api
from app.services.followup_manual import (
    _agendar_data,
    criar_agendamento_manual,
    validar_primeiro_envio_manual,
)


router = APIRouter(prefix="/api/followup/manual", tags=["Follow-up Manual"])


class EtapaManual(BaseModel):
    modelo: int | None = Field(default=None, ge=1, le=10)
    intervalo_minutos: int = Field(ge=1, le=43200)
    texto_confirmado: str = Field(min_length=1, max_length=4000)


class AgendarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    leads: list[int] = Field(min_length=1, max_length=500)
    etapas: list[EtapaManual] = Field(min_length=1, max_length=10)
    contato_autorizado: bool
    primeiro_envio_em: datetime | None = None


class ConsultarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    leads: list[int] = Field(min_length=1, max_length=500)


class PreverManual(BaseModel):
    empresa_id: int = Field(gt=0)
    intervalos: list[Annotated[int, Field(ge=1, le=43200)]] = Field(min_length=1, max_length=10)
    primeiro_envio_em: datetime | None = None


def _validar_data_escolhida(config, data):
    if data is None:
        return

    permitido, motivo = validar_primeiro_envio_manual(
        config, data
    )

    if not permitido:
        mensagens = {
            "data_sem_fuso_horario":
                "Informe uma data com fuso horario.",
            "data_deve_ser_futura":
                "Escolha uma data e horario futuros.",
            "horario_fora_do_periodo_permitido":
                "O horario escolhido esta fora do periodo permitido.",
        }

        raise HTTPException(
            422,
            mensagens.get(motivo, motivo),
        )


def validar_empresa_manual(db, identidade, empresa_id):
    empresa = db.query(Empresa).filter_by(id=empresa_id, status="ativa").first()
    if empresa is None:
        raise HTTPException(403, "Empresa não autorizada.")
    nivel = identidade["nivel"]
    empresa_login = identidade["empresa_id"]
    if (
        nivel == "orion_admin" or
        nivel in {"admin_empresa", "parceiro_admin"} and empresa_login == empresa_id or
        nivel == "parceiro_admin" and empresa.parceiro_id == empresa_login
    ):
        return
    raise HTTPException(403, "Empresa não autorizada.")


@router.post("/previsao")
def prever_agendamento_manual(
    dados: PreverManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    validar_empresa_manual(db, identidade, dados.empresa_id)
    config = db.query(FollowupConfiguracao).filter_by(empresa_id=dados.empresa_id, ativo=True).first()
    if config is None:
        raise HTTPException(409, "O Follow-up está desativado nesta empresa.")
    _validar_data_escolhida(
        config, dados.primeiro_envio_em
    )

    base = datetime.now(timezone.utc)
    horarios = []

    for indice, minutos in enumerate(dados.intervalos):
        if indice == 0 and dados.primeiro_envio_em is not None:
            base = dados.primeiro_envio_em.astimezone(timezone.utc)
        else:
            base = _agendar_data(config, base, minutos)

        horarios.append(base)
    return {"horarios": horarios, "fuso": config.fuso_horario}


@router.post("/elegibilidade")
def consultar_elegibilidade(
    dados: ConsultarManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    validar_empresa_manual(db, identidade, dados.empresa_id)
    return {
        lead_id: criar_agendamento_manual(
            db, empresa_id=dados.empresa_id, lead_id=lead_id, operador_id=identidade["usuario_id"],
            plano=[{"intervalo_minutos": 1}], somente_consulta=True,
        )[1] for lead_id in dict.fromkeys(dados.leads)
    }


@router.post("/agendar")
def agendar(
    dados: AgendarManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    validar_empresa_manual(db, identidade, dados.empresa_id)
    if not dados.contato_autorizado:
        raise HTTPException(422, "Confirme o relacionamento comercial e a permissão de contato.")
    config = db.query(FollowupConfiguracao).filter_by(
        empresa_id=dados.empresa_id, ativo=True,
    ).first()

    if config is None:
        raise HTTPException(
            409, "O Follow-up esta desativado nesta empresa."
        )

    _validar_data_escolhida(
        config, dados.primeiro_envio_em
    )

    modelos = {
        item.numero_tentativa: item.texto for item in db.query(FollowupModeloMensagem).filter_by(
            empresa_id=dados.empresa_id, ativo=True,
        )
    }
    plano = []

    for etapa in dados.etapas:
        if etapa.modelo is None:
            texto = etapa.texto_confirmado.strip()

            if not texto:
                raise HTTPException(
                    422,
                    "A mensagem personalizada nao pode estar vazia.",
                )

            origem = "personalizada"

        else:
            texto = modelos.get(etapa.modelo)

            if not texto or texto != etapa.texto_confirmado:
                raise HTTPException(
                    409,
                    "Um dos modelos mudou ou foi desativado. Revise a previa.",
                )

            origem = "modelo"

        plano.append({
            "texto": texto,
            "intervalo_minutos": etapa.intervalo_minutos,
            "origem": origem,
            "modelo": etapa.modelo,
        })

    resultados = []
    for lead_id in sorted(set(dados.leads)):
        try:
            registro, motivo = criar_agendamento_manual(
                db, empresa_id=dados.empresa_id, lead_id=lead_id,
                operador_id=identidade["usuario_id"], plano=plano,
                primeiro_envio_em=dados.primeiro_envio_em,
            )
            agendamento_id = registro.id if registro else None
            db.commit()
        except Exception:
            db.rollback()
            raise
        resultados.append({"lead_id": lead_id, "agendamento_id": agendamento_id, "situacao": motivo})
    return {"resultados": resultados}

class CancelarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    agendamentos: list[Annotated[int, Field(gt=0)]] = Field(
        min_length=1, max_length=500,
    )


@router.post("/cancelar")
def cancelar_agendamentos(
    dados: CancelarManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    from app.services.followup_gerenciamento_service import (
        cancelar_agendamento_followup,
    )

    validar_empresa_manual(db, identidade, dados.empresa_id)

    resultados = []

    for agendamento_id in sorted(set(dados.agendamentos)):
        try:
            sucesso, motivo = cancelar_agendamento_followup(
                db,
                empresa_id=dados.empresa_id,
                agendamento_id=agendamento_id,
                operador_id=identidade["usuario_id"],
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        resultados.append({
            "agendamento_id": agendamento_id,
            "sucesso": sucesso,
            "situacao": motivo,
        })

    return {"resultados": resultados}


class ReagendarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    agendamento_id: int = Field(gt=0)
    nova_data: datetime


@router.post("/reagendar")
def reagendar_agendamento(
    dados: ReagendarManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    from app.services.followup_gerenciamento_service import reagendar_followup

    validar_empresa_manual(db, identidade, dados.empresa_id)

    try:
        sucesso, motivo = reagendar_followup(
            db,
            empresa_id=dados.empresa_id,
            agendamento_id=dados.agendamento_id,
            nova_data=dados.nova_data,
            operador_id=identidade["usuario_id"],
        )

        if sucesso:
            db.commit()
        else:
            db.rollback()

    except Exception:
        db.rollback()
        raise

    return {
        "agendamento_id": dados.agendamento_id,
        "sucesso": sucesso,
        "situacao": motivo,
    }


class PausarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    agendamento_id: int = Field(gt=0)


class RetomarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    agendamento_id: int = Field(gt=0)
    nova_data: datetime | None = None


@router.post("/pausar")
def pausar_manual(
    dados: PausarManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    from app.services.followup_gerenciamento_service import (
        pausar_agendamento_followup,
    )

    validar_empresa_manual(
        db, identidade, dados.empresa_id
    )

    try:
        sucesso, situacao = pausar_agendamento_followup(
            db,
            empresa_id=dados.empresa_id,
            agendamento_id=dados.agendamento_id,
            operador_id=identidade["usuario_id"],
        )

        if sucesso:
            db.commit()
        else:
            db.rollback()

    except Exception:
        db.rollback()
        raise

    return {
        "agendamento_id": dados.agendamento_id,
        "sucesso": sucesso,
        "situacao": situacao,
    }


@router.post("/retomar")
def retomar_manual(
    dados: RetomarManual,
    identidade: dict = Depends(exigir_usuario_api),
    db: Session = Depends(obter_db_api),
):
    from app.services.followup_gerenciamento_service import (
        retomar_agendamento_followup,
    )

    validar_empresa_manual(
        db, identidade, dados.empresa_id
    )

    try:
        sucesso, situacao = retomar_agendamento_followup(
            db,
            empresa_id=dados.empresa_id,
            agendamento_id=dados.agendamento_id,
            operador_id=identidade["usuario_id"],
            nova_data=dados.nova_data,
        )

        if sucesso:
            db.commit()
        else:
            db.rollback()

    except Exception:
        db.rollback()
        raise

    return {
        "agendamento_id": dados.agendamento_id,
        "sucesso": sucesso,
        "situacao": situacao,
    }
