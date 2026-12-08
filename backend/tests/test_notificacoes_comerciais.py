import itertools
import importlib.util
import os
from pathlib import Path
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import requests
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ["PYTHON_DOTENV_DISABLED"] = "1"

from app.models.models import ConexaoCanal, Conversa, Empresa, EmpresaAtendimentoConfig, Lead, Mensagem
from app.models.notificacoes_comerciais import NotificacaoComercial as Notificacao, TentativaNotificacaoComercial as Tentativa
from app.services.notificacoes_comerciais import enfileirar_notificacoes, obter_destinatario_notificacao
from app.services import notificacoes_comerciais_worker as worker


class NotificacoesComerciaisTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        porta = os.getenv("ORION_FOLLOWUP_TEST_PORT", "55432")
        assert porta in ("5432", "55432")
        cls.engine = create_engine(f"postgresql+psycopg2://orion_test@127.0.0.1:{porta}/orion_crm_followup_test")
        cls.addClassCleanup(cls.engine.dispose)
        with cls.engine.connect() as conexao:
            assert conexao.execute(text("SELECT current_database(), current_user")).one() == (
                "orion_crm_followup_test", "orion_test",
            )

    def setUp(self):
        conn = self.engine.connect()
        self.addCleanup(conn.close)
        tx = conn.begin()
        self.addCleanup(tx.rollback)
        self.sessoes = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")
        self.db = self.sessoes()
        self.addCleanup(self.db.close)
        empresa = Empresa(nome=f"Notificação teste {uuid4()}", slug=str(uuid4()), tipo="cliente")
        self.db.add(empresa)
        self.db.flush()
        self.empresa = empresa.id
        self.config = EmpresaAtendimentoConfig(
            empresa_id=self.empresa, whatsapp_notificacao="558500000001", notificacao_leads_modo="todas",
            notificacao_leads_ativada_em=worker.agora() - timedelta(minutes=10),
        )
        self.conexao = ConexaoCanal(
            empresa_id=self.empresa, canal="whatsapp", provedor="waha", sessao_waha=f"teste-{uuid4()}",
            ativo=True, sofia_ativa=True,
        )
        self.db.add_all([self.config, self.conexao])
        self.db.flush()
        self.sessao = self.conexao.sessao_waha
        self.conexao_id = self.conexao.id

    def criar_lead(self, antigo=False):
        conversa = Conversa(
            empresa_id=self.empresa, canal="whatsapp", identificador="558500000002@c.us", nome="Contato Fictício",
            telefone="558500000002", conexao_canal_id=self.conexao_id, historico="", etapa="inicio",
        )
        conversa.identificador = f"{uuid4()}@c.us"
        self.db.add(conversa)
        self.db.flush()
        lead = Lead(
            empresa_id=self.empresa, conversa_id=conversa.id, status="Em atendimento", temperatura="fria", score=0,
            criado_em=(worker.agora() - timedelta(days=1 if antigo else 0)).replace(tzinfo=None),
        )
        self.db.add(lead)
        mensagem = Mensagem(empresa_id=self.empresa, conversa_id=conversa.id, texto="Oi", remetente="cliente", from_me=False)
        self.db.add(mensagem)
        self.db.flush()
        return lead, conversa, mensagem.id

    def enfileirar(self, caso, *, temperatura=None, obrigatoria=None, conexao_id=None):
        lead, conversa, mensagem_id = caso
        enfileirar_notificacoes(
            self.db, lead=lead, conversa=conversa, mensagem_id=mensagem_id, nome_empresa="Empresa Fictícia",
            conexao_id=self.conexao_id if conexao_id is None else conexao_id, sessao=self.sessao,
            classificacao=dict(temperatura=temperatura, score=2) if temperatura else None, obrigatoria=obrigatoria,
        )

    def test_oi_nao_qualificado_idempotencia_e_sem_retroativo(self):
        caso = self.criar_lead()
        self.enfileirar(caso)
        self.enfileirar(caso, temperatura="quente")
        self.enfileirar(self.criar_lead(antigo=True))
        alerta = self.db.query(Notificacao).filter_by(empresa_id=self.empresa).one()
        self.assertIn("Temperatura: Ainda não qualificada", alerta.texto)
        self.assertIn("Mensagem recebida: Oi", alerta.texto)
        self.assertNotIn("Pontuação", alerta.texto)

    def test_todas_combinacoes_e_mudanca_de_temperatura(self):
        self.config.notificacao_leads_modo = "temperaturas"
        opcoes = ("fria", "morna", "quente")
        for qtd in range(1, 4):
            for selecao in itertools.combinations(opcoes, qtd):
                self.config.notificacao_leads_temperaturas = list(selecao)
                for triagem in (None, *opcoes):
                    caso = self.criar_lead()
                    self.enfileirar(caso, temperatura=triagem)
                    alertas = self.db.query(Notificacao).filter_by(lead_id=caso[0].id)
                    self.assertEqual(alertas.count(), int(triagem in selecao))
                    self.enfileirar(caso, temperatura=selecao[0])
                    self.assertEqual(alertas.count(), 1)

    def test_alertas_obrigatorios_e_conexao_de_outra_empresa(self):
        self.config.notificacao_leads_modo = "desativado"
        self.enfileirar(self.criar_lead())
        for tipo in ("encaminhamento", "pedido_humano"):
            caso = self.criar_lead()
            self.enfileirar(caso, obrigatoria=(tipo, "Modelo existente"))
            self.enfileirar(caso, obrigatoria=(tipo, "Modelo existente"))
        outra = Empresa(nome=f"Outra {uuid4()}", slug=str(uuid4()), tipo="cliente")
        self.db.add(outra)
        self.db.flush()
        conexao = ConexaoCanal(empresa_id=outra.id, canal="whatsapp", provedor="waha", sessao_waha=f"outra-{uuid4()}")
        self.db.add(conexao)
        self.db.flush()
        self.enfileirar(self.criar_lead(), obrigatoria=("pedido_humano", "Outro"), conexao_id=conexao.id)
        self.assertEqual({item.tipo for item in self.db.query(Notificacao).filter_by(empresa_id=self.empresa)},
                         {"encaminhamento", "pedido_humano"})
        self.assertEqual(self.db.query(Notificacao).filter_by(empresa_id=self.empresa).count(), 2)

    def test_mudanca_destinatario_e_legado(self):
        self.enfileirar(self.criar_lead())
        self.config.whatsapp_notificacao = "558500000003"
        self.db.commit()
        transporte = Mock(return_value=("aceita", "http_aceito", 200, "wa-id"))
        self.assertTrue(worker.executar_ciclo(self.sessoes, transporte))
        self.assertEqual(transporte.call_args.args[1], "558500000003@c.us")
        self.db.expire_all()
        tentativa = self.db.query(Tentativa).join(Notificacao).filter(Notificacao.empresa_id == self.empresa).one()
        self.assertEqual((tentativa.http_status, tentativa.waha_id), (200, "wa-id"))
        with patch.dict(os.environ, {"LUCIANO_WHATSAPP_LID": "123@lid"}):
            forway = SimpleNamespace(empresa_id=1, whatsapp_notificacao="558500000003",
                                     notificacao_destino_personalizado=False)
            self.assertEqual(obter_destinatario_notificacao(forway, 1), "558500000003@c.us")
            forway.whatsapp_notificacao = "inválido"
            self.assertIsNone(obter_destinatario_notificacao(forway, 1))
            forway.whatsapp_notificacao = None
            self.assertEqual(obter_destinatario_notificacao(forway, 1), "123@lid")
            forway.notificacao_destino_personalizado = True
            self.assertIsNone(obter_destinatario_notificacao(forway, 1))
            outra_empresa = SimpleNamespace(empresa_id=2, whatsapp_notificacao="558500000004",
                                            notificacao_destino_personalizado=True)
            self.assertIsNone(obter_destinatario_notificacao(outra_empresa, 1))
            self.assertEqual(obter_destinatario_notificacao(outra_empresa, 2), "558500000004@c.us")
            self.assertIsNone(obter_destinatario_notificacao(None, 2))

    def test_reativacao_cancela_opcional_pendente_da_configuracao_anterior(self):
        self.enfileirar(self.criar_lead())
        self.config.notificacao_leads_ativada_em = worker.agora() + timedelta(seconds=1)
        self.db.commit()
        transporte = Mock()
        self.assertFalse(worker.executar_ciclo(self.sessoes, transporte))
        transporte.assert_not_called()
        self.db.expire_all()
        item = self.db.query(Notificacao).filter_by(empresa_id=self.empresa).one()
        self.assertEqual((item.estado, item.motivo), ("cancelada", "preferencia_alterada"))

    def test_timeout_interrupcao_e_sem_reenvio(self):
        self.enfileirar(self.criar_lead())
        self.db.commit()
        com_timeout = Mock(side_effect=requests.ReadTimeout)
        transporte = lambda *args: worker.transportar(*args, post=com_timeout)
        self.assertTrue(worker.executar_ciclo(self.sessoes, transporte))
        self.assertFalse(worker.executar_ciclo(self.sessoes, transporte))
        self.assertEqual(com_timeout.call_count, 1)
        self.enfileirar(self.criar_lead())
        self.db.commit()
        with self.sessoes() as db, db.begin():
            reserva = worker.reservar(db)
            item = db.get(Notificacao, reserva[0])
            item.iniciado_em = worker.agora() - worker.EXPIRACAO - timedelta(seconds=1)
        self.assertFalse(worker.executar_ciclo(self.sessoes, transporte))
        self.db.expire_all()
        self.assertEqual(self.db.get(Notificacao, reserva[0]).estado, "inconclusiva")

    def test_falha_http_limite_e_ack_antecipado(self):
        rota = SimpleNamespace(origem="https://waha.invalid", sessao="teste", headers={})
        for codigo, estado in ((400, "falha"), (408, "inconclusiva"), (429, "repetir"), (503, "inconclusiva")):
            self.assertEqual(worker.transportar(rota, "teste", "teste", Mock(return_value=Mock(status_code=codigo)))[0], estado)
        self.enfileirar(self.criar_lead())
        self.db.commit()
        with self.sessoes() as db, db.begin():
            reserva = worker.reservar(db)
            db.execute(text("""
                INSERT INTO central_ack_pendente (empresa_id, conexao_id, sessao, mensagem_waha, ack)
                VALUES (:empresa,:conexao,:sessao,'wa-ack',2)
            """), dict(empresa=self.empresa, conexao=self.conexao_id, sessao=self.sessao))
            worker.finalizar(db, reserva, ("aceita", "http_aceito", 200, "wa-ack"))
        self.db.expire_all()
        item = self.db.get(Notificacao, reserva[0])
        self.assertEqual((item.estado, item.ack), ("entregue", 2))
        self.assertIsNotNone(item.entregue_em)

    def test_persistencia_configuracao_respeita_empresa_e_destinatario(self):
        arquivo = Path(__file__).resolve().parents[2] / "dashboard/services/empresa_atendimento_service.py"
        spec = importlib.util.spec_from_file_location("ficha_notificacao_teste", arquivo)
        ficha = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"database.db": SimpleNamespace(conectar=None)}):
            spec.loader.exec_module(ficha)
        with self.db.connection().connection.cursor() as cursor:
            with self.assertRaises(PermissionError):
                ficha._exigir_admin(cursor, self.empresa, "admin_empresa", self.empresa + 1)
            with self.assertRaises(PermissionError):
                ficha._exigir_admin(cursor, self.empresa, "vendedor", self.empresa)
            with self.assertRaises(PermissionError):
                ficha._exigir_admin(cursor, self.empresa, "parceiro_admin", self.empresa + 1)
            ficha._exigir_admin(cursor, self.empresa, "admin_empresa", self.empresa)
            ficha._exigir_admin(cursor, self.empresa, "parceiro_admin", self.empresa)
            with self.assertRaises(ValueError):
                ficha._gravar_notificacao(cursor, self.empresa, "inválido", "todas", [])
            ficha._gravar_notificacao(
                cursor, self.empresa, "558500000011", "temperaturas", ["fria", "quente"],
                responsavel_leads="Responsável teste", email_notificacao="alertas@example.invalid",
            )
        self.db.refresh(self.config)
        self.assertEqual(self.config.notificacao_leads_temperaturas, ["fria", "quente"])
        self.assertTrue(self.config.notificacao_destino_personalizado)
        self.assertEqual(self.config.whatsapp_notificacao, "558500000011")
        self.assertEqual(self.config.responsavel_leads, "Responsável teste")
        self.assertEqual(self.config.email_notificacao, "alertas@example.invalid")

    def test_entrada_whatsapp_oi_duplicidade_e_encaminhamentos(self):
        from app.database import database

        with patch.dict(os.environ, {"OPENAI_API_KEY": "chave-ficticia"}):
            import main

        self.db.commit()

        def receber(texto, telefone, externo, etapa, temperatura, score):
            dados = main.MensagemRequest(
                empresa_id=self.empresa, nome="Contato Fictício", canal="whatsapp",
                telefone=telefone, identificador=f"{telefone}@c.us",
                mensagem=texto, mensagem_id_externo=externo,
            )
            dados._conexao_waha_id = self.conexao_id
            dados._sessao_notificacao = self.sessao

            def sofia(conversa, _texto, **_):
                conversa.etapa = etapa
                return "Resposta simulada", dict(temperatura=temperatura, prioridade="baixa", score=score)

            with patch.object(main, "SessionLocal", self.sessoes), patch.object(
                database, "SessionLocal", self.sessoes,
            ), patch.object(
                main, "conduzir_conversa", side_effect=sofia,
            ), patch.object(main, "gerar_resumo_vendedor", return_value="Resumo existente"), patch(
                "requests.sessions.Session.request", side_effect=AssertionError("Rede proibida"),
            ):
                resultado = main.receber_mensagem(dados)
            self.assertNotIn("erro", resultado, resultado)
            return resultado

        externo = str(uuid4())
        oi = receber("Oi", "558500000002", externo, "inicio", "fria", 0)
        dup = receber("Oi", "558500000002", externo, "inicio", "fria", 0)
        self.assertEqual(dup["status"], "mensagem_duplicada")
        self.config.notificacao_leads_modo = "desativado"
        self.db.commit()
        comercial = receber("Quero orçamento", "558500000003", str(uuid4()), "aguardando_humano", "quente", 5)
        humano = receber("Quero falar com um atendente", "558500000004", str(uuid4()), "aguardando_humano", "fria", 0)
        self.db.expire_all()
        alertas = {item.tipo: item for item in self.db.query(Notificacao).filter_by(empresa_id=self.empresa)}
        self.assertEqual({tipo: item.lead_id for tipo, item in alertas.items()}, {
            "nova_lead": oi["lead_id"], "encaminhamento": comercial["lead_id"], "pedido_humano": humano["lead_id"],
        })
        self.assertIn("Mensagem recebida: Oi", alertas["nova_lead"].texto)
        self.assertIn("Nova lead qualificada", alertas["encaminhamento"].texto)
        self.assertIn("Solicitacao de atendimento humano", alertas["pedido_humano"].texto)
