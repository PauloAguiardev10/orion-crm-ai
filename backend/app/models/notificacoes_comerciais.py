from sqlalchemy import (
    CheckConstraint, Column, DateTime, ForeignKey, ForeignKeyConstraint, Index,
    Integer, String, Text, UniqueConstraint, func,
)

from app.database.database import Base


class NotificacaoComercial(Base):
    __tablename__ = "notificacoes_comerciais"
    __table_args__ = (
        UniqueConstraint("empresa_id", "chave", name="uq_notificacao_comercial_evento"),
        UniqueConstraint("empresa_id", "conexao_id", "sessao", "waha_id", name="uq_notificacao_comercial_waha"),
        ForeignKeyConstraint(["empresa_id", "lead_id"], ["leads.empresa_id", "leads.id"]),
        ForeignKeyConstraint(["empresa_id", "conexao_id"], ["conexoes_canais.empresa_id", "conexoes_canais.id"]),
        CheckConstraint("tipo IN ('nova_lead', 'encaminhamento', 'pedido_humano')", name="ck_notificacao_tipo"),
        CheckConstraint(
            "estado IN ('pendente', 'enviando', 'aceita', 'entregue', 'falha', 'inconclusiva', 'cancelada')",
            name="ck_notificacao_estado",
        ),
        Index("ix_notificacao_comercial_fila", "estado", "disponivel_em", "id"),
    )

    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, nullable=False)
    lead_id = Column(Integer, nullable=False)
    conexao_id = Column(Integer, nullable=False)
    sessao = Column(String(120), nullable=False)
    chave = Column(String(100), nullable=False)
    tipo = Column(String(20), nullable=False)
    estado = Column(String(16), nullable=False, server_default="pendente")
    temperatura = Column(String(10))
    texto = Column(Text, nullable=False)
    destinatario = Column(String(80))
    waha_id = Column(String(180))
    ack = Column(Integer)
    criado_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    disponivel_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    iniciado_em = Column(DateTime(timezone=True))
    entregue_em = Column(DateTime(timezone=True))
    motivo = Column(String(60))


class TentativaNotificacaoComercial(Base):
    __tablename__ = "notificacoes_comerciais_tentativas"
    __table_args__ = (
        UniqueConstraint("notificacao_id", "numero", name="uq_notificacao_comercial_tentativa"),
    )

    id = Column(Integer, primary_key=True)
    notificacao_id = Column(Integer, ForeignKey("notificacoes_comerciais.id"), nullable=False)
    numero = Column(Integer, nullable=False)
    destinatario = Column(String(80), nullable=False)
    iniciada_em = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finalizada_em = Column(DateTime(timezone=True))
    http_status = Column(Integer)
    waha_id = Column(String(180))
    resultado = Column(String(60))
