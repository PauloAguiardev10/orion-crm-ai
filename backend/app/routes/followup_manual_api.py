from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.models.models import Empresa, FollowupConfiguracao, FollowupModeloMensagem
from app.services.followup_dependencia_api import exigir_usuario_api, obter_db_api
from app.services.followup_manual import _agendar_data, criar_agendamento_manual


router = APIRouter(prefix="/api/followup/manual", tags=["Follow-up Manual"])


class EtapaManual(BaseModel):
    modelo: int = Field(ge=1, le=10)
    intervalo_minutos: int = Field(ge=1, le=43200)
    texto_confirmado: str = Field(min_length=1, max_length=4000)


class AgendarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    leads: list[int] = Field(min_length=1, max_length=500)
    etapas: list[EtapaManual] = Field(min_length=1, max_length=10)
    contato_autorizado: bool


class ConsultarManual(BaseModel):
    empresa_id: int = Field(gt=0)
    leads: list[int] = Field(min_length=1, max_length=500)


class PreverManual(BaseModel):
    empresa_id: int = Field(gt=0)
    intervalos: list[Annotated[int, Field(ge=1, le=43200)]] = Field(min_length=1, max_length=10)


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
    base = datetime.now(timezone.utc)
    horarios = []
    for minutos in dados.intervalos:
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
    modelos = {
        item.numero_tentativa: item.texto for item in db.query(FollowupModeloMensagem).filter_by(
            empresa_id=dados.empresa_id, ativo=True,
        )
    }
    plano = []
    for etapa in dados.etapas:
        texto = modelos.get(etapa.modelo)
        if not texto or texto != etapa.texto_confirmado:
            raise HTTPException(409, "Um dos modelos mudou ou foi desativado. Revise a prévia.")
        plano.append({"texto": texto, "intervalo_minutos": etapa.intervalo_minutos})
    resultados = []
    for lead_id in sorted(set(dados.leads)):
        try:
            registro, motivo = criar_agendamento_manual(
                db, empresa_id=dados.empresa_id, lead_id=lead_id,
                operador_id=identidade["usuario_id"], plano=plano,
            )
            agendamento_id = registro.id if registro else None
            db.commit()
        except Exception:
            db.rollback()
            raise
        resultados.append({"lead_id": lead_id, "agendamento_id": agendamento_id, "situacao": motivo})
    return {"resultados": resultados}
