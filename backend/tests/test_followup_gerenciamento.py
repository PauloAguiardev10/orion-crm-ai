from datetime import datetime, timedelta, timezone
import unittest

import test_followup_automatico as base

from app.models.models import FollowupAgendamento
from app.services.followup_gerenciamento_service import (
    cancelar_agendamento_followup,
    reagendar_followup,
    pausar_agendamento_followup,
    retomar_agendamento_followup,
)
from app.services.followup_processamento_service import (
    reservar_agendamento_pendente,
    confirmar_inicio_envio_followup,
)


class FollowupGerenciamentoTest(unittest.TestCase):

    setUpClass = classmethod(
        base.FollowupAutomaticoTest.setUpClass.__func__
    )
    tearDownClass = classmethod(
        base.FollowupAutomaticoTest.tearDownClass.__func__
    )

    setUp = base.FollowupAutomaticoTest.setUp
    criar_empresa = base.FollowupAutomaticoTest.criar_empresa
    nova_lead = base.FollowupAutomaticoTest.nova_lead
    mensagem = base.FollowupAutomaticoTest.mensagem
    confirmar = base.FollowupAutomaticoTest.confirmar
    marcar_idade = base.FollowupAutomaticoTest.marcar_idade
    agendar = base.FollowupAutomaticoTest.agendar
    agendamentos = base.FollowupAutomaticoTest.agendamentos

    def preparar(self):
        with self.sessoes() as db:
            lead = self.nova_lead(db)
            self.confirmar(db, lead)
            self.marcar_idade(lead, 6)
            lead_id = lead.id
            db.commit()

        self.assertEqual(self.agendar(), 1)

        with self.sessoes() as db:
            item, = self.agendamentos(db, lead_id)
            return item.id, lead_id

    def argumentos(self, agendamento_id):
        return dict(
            empresa_id=self.empresa,
            agendamento_id=agendamento_id,
            operador_id=1,
        )

    def test_cancelamento_e_auditoria(self):
        agendamento_id, lead_id = self.preparar()

        with self.sessoes() as db:
            args = self.argumentos(agendamento_id)

            self.assertEqual(
                cancelar_agendamento_followup(db, **args),
                (True, "agendamento_cancelado"),
            )

            item = db.get(FollowupAgendamento, agendamento_id)

            self.assertEqual(item.status, "cancelado")
            self.assertEqual(item.cancelado_por_usuario_id, 1)
            self.assertEqual(
                item.motivo_cancelamento,
                "cancelamento_manual",
            )
            self.assertIsNotNone(item.cancelado_em)
            self.assertIsNone(item.reserva_token)

            marco = item.cancelado_em

            self.assertEqual(
                cancelar_agendamento_followup(db, **args),
                (True, "agendamento_ja_cancelado"),
            )
            self.assertEqual(item.cancelado_em, marco)

            self.assertIsNone(
                reservar_agendamento_pendente(
                    db,
                    empresa_id=self.empresa,
                    agora=item.agendado_para,
                )[0]
            )

            db.commit()

        self.assertEqual(self.agendar(), 0)

        with self.sessoes() as db:
            self.assertEqual(
                len(self.agendamentos(db, lead_id)), 1
            )

    def test_isolamento_entre_empresas(self):
        agendamento_id, _ = self.preparar()

        with self.sessoes() as db:
            item = db.get(FollowupAgendamento, agendamento_id)
            args = self.argumentos(agendamento_id)
            args["empresa_id"] = self.outra_empresa

            for funcao in (
                cancelar_agendamento_followup,
                pausar_agendamento_followup,
                retomar_agendamento_followup,
            ):
                self.assertEqual(
                    funcao(db, **args),
                    (False, "agendamento_nao_encontrado"),
                )

            self.assertEqual(
                reagendar_followup(
                    db, **args, nova_data=item.agendado_para
                ),
                (False, "agendamento_nao_encontrado"),
            )

            self.assertEqual(item.status, "pendente")

    def test_bloqueio_apos_inicio_envio(self):
        agendamento_id, _ = self.preparar()

        with self.sessoes() as db:
            item = db.get(FollowupAgendamento, agendamento_id)
            agora = item.agendado_para

            self.assertEqual(
                reservar_agendamento_pendente(
                    db, empresa_id=self.empresa, agora=agora
                ),
                (agendamento_id, "reservado"),
            )

            db.refresh(item)

            self.assertTrue(
                confirmar_inicio_envio_followup(
                    db,
                    empresa_id=self.empresa,
                    agendamento_id=agendamento_id,
                    reserva_token=item.reserva_token,
                    agora=agora,
                )[0]
            )

            args = self.argumentos(agendamento_id)

            for funcao in (
                cancelar_agendamento_followup,
                pausar_agendamento_followup,
            ):
                self.assertEqual(
                    funcao(db, **args),
                    (False, "envio_ja_iniciado"),
                )

            self.assertEqual(item.status, "processando")

    def test_reagendamento_e_auditoria(self):
        agendamento_id, _ = self.preparar()

        with self.sessoes() as db:
            item = db.get(FollowupAgendamento, agendamento_id)
            anterior = item.agendado_para
            nova_data = anterior + timedelta(days=7)
            args = self.argumentos(agendamento_id)

            self.assertEqual(
                reagendar_followup(
                    db, **args, nova_data=nova_data
                ),
                (True, "agendamento_atualizado"),
            )

            self.assertEqual(item.agendado_para, nova_data)
            self.assertEqual(
                item.agendado_para_anterior, anterior
            )
            self.assertEqual(item.quantidade_reagendamentos, 1)
            self.assertEqual(item.reagendado_por_usuario_id, 1)
            self.assertIsNotNone(item.reagendado_em)

            self.assertEqual(
                reagendar_followup(
                    db, **args, nova_data=nova_data
                ),
                (True, "agendamento_sem_alteracao"),
            )
            self.assertEqual(item.quantidade_reagendamentos, 1)

            self.assertIsNone(
                reservar_agendamento_pendente(
                    db, empresa_id=self.empresa, agora=anterior
                )[0]
            )

    def test_reagendamento_data_invalida(self):
        agendamento_id, _ = self.preparar()

        with self.sessoes() as db:
            args = self.argumentos(agendamento_id)
            item = db.get(FollowupAgendamento, agendamento_id)
            anterior = item.agendado_para

            self.assertEqual(
                reagendar_followup(
                    db, **args, nova_data=datetime.now()
                ),
                (False, "data_sem_fuso_horario"),
            )

            self.assertEqual(
                reagendar_followup(
                    db,
                    **args,
                    nova_data=datetime.now(timezone.utc)
                    - timedelta(days=1),
                ),
                (False, "data_deve_ser_futura"),
            )

            self.assertEqual(item.agendado_para, anterior)

    def test_pausa_retomada_e_auditoria(self):
        agendamento_id, _ = self.preparar()

        with self.sessoes() as db:
            item = db.get(FollowupAgendamento, agendamento_id)
            args = self.argumentos(agendamento_id)
            nova_data = item.agendado_para + timedelta(days=7)

            self.assertEqual(
                pausar_agendamento_followup(db, **args),
                (True, "agendamento_pausado"),
            )
            self.assertEqual(item.status, "pausado")
            self.assertEqual(item.quantidade_pausas, 1)
            self.assertEqual(item.pausado_por_usuario_id, 1)
            self.assertIsNotNone(item.pausado_em)

            self.assertEqual(
                pausar_agendamento_followup(db, **args),
                (True, "agendamento_ja_pausado"),
            )
            self.assertEqual(item.quantidade_pausas, 1)

            self.assertIsNone(
                reservar_agendamento_pendente(
                    db,
                    empresa_id=self.empresa,
                    agora=item.agendado_para,
                )[0]
            )

            self.assertEqual(
                retomar_agendamento_followup(
                    db, **args, nova_data=nova_data
                ),
                (True, "agendamento_retomado"),
            )

            self.assertEqual(item.status, "pendente")
            self.assertEqual(item.agendado_para, nova_data)
            self.assertEqual(item.retomado_por_usuario_id, 1)
            self.assertIsNotNone(item.retomado_em)

    def test_resposta_cancela_agendamento_pausado(self):
        agendamento_id, lead_id = self.preparar()

        with self.sessoes() as db:
            args = self.argumentos(agendamento_id)

            self.assertTrue(
                pausar_agendamento_followup(db, **args)[0]
            )

            lead = db.get(base.Lead, lead_id)
            self.mensagem(db, lead, "cliente")
            db.flush()

            item = db.get(FollowupAgendamento, agendamento_id)
            db.refresh(item)

            self.assertEqual(item.status, "cancelado")

            self.assertEqual(
                retomar_agendamento_followup(db, **args),
                (False, "agendamento_nao_pausado"),
            )



from datetime import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.models.models import (
    ConexaoCanal,
    Conversa,
    Especialista,
    FollowupConfiguracao,
)
from app.services.followup_manual import (
    criar_agendamento_manual,
    etapa_manual,
    criar_proxima_manual,
    validar_primeiro_envio_manual,
)


class FollowupManualTest(unittest.TestCase):

    setUpClass = classmethod(
        base.FollowupAutomaticoTest.setUpClass.__func__
    )
    tearDownClass = classmethod(
        base.FollowupAutomaticoTest.tearDownClass.__func__
    )

    setUp = base.FollowupAutomaticoTest.setUp
    criar_empresa = base.FollowupAutomaticoTest.criar_empresa
    nova_lead = base.FollowupAutomaticoTest.nova_lead
    mensagem = base.FollowupAutomaticoTest.mensagem

    def preparar_manual(self, db):
        especialista = Especialista(
            empresa_id=self.empresa,
            nome="Vendedor teste manual",
        )
        db.add(especialista)
        db.flush()

        conexao = ConexaoCanal(
            empresa_id=self.empresa,
            provedor="waha",
            canal="whatsapp",
            sessao_waha=f"manual-{uuid4()}",
            especialista_id=especialista.id,
            ativo=True,
            operacao_suspensa=False,
        )
        db.add(conexao)
        db.flush()

        lead = self.nova_lead(
            db,
            anuncio=False,
            conexao_canal_id=conexao.id,
        )
        lead.especialista_id = especialista.id
        db.flush()

        config = db.query(FollowupConfiguracao).filter_by(
            empresa_id=self.empresa
        ).one()

        config.segunda_sexta_inicio = time(0)
        config.segunda_sexta_fim = time(23, 59, 59)
        config.sabado_inicio = time(0)
        config.sabado_fim = time(23, 59, 59)
        config.sabado_ativo = True
        config.domingo_ativo = True
        db.flush()

        plano = [
            {
                "texto": "Primeira mensagem personalizada",
                "intervalo_minutos": 180,
                "origem": "personalizado",
                "modelo": None,
            },
            {
                "texto": "Segunda mensagem personalizada",
                "intervalo_minutos": 40,
                "origem": "personalizado",
                "modelo": None,
            },
        ]

        return lead, conexao, config, plano

    def criar_manual(self, db, lead, plano, data):
        return criar_agendamento_manual(
            db,
            empresa_id=self.empresa,
            lead_id=lead.id,
            operador_id=1,
            plano=plano,
            primeiro_envio_em=data,
        )

    def test_mensagem_personalizada_data_e_conexao(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            data = datetime.now(timezone.utc) + timedelta(hours=2)

            item, motivo = self.criar_manual(
                db, lead, plano, data
            )

            self.assertEqual(motivo, "agendado")
            self.assertIsNotNone(item)
            self.assertEqual(item.modalidade, "manual")
            self.assertEqual(item.agendado_para, data)
            self.assertEqual(item.conexao_manual_id, conexao.id)
            self.assertEqual(item.operador_manual_id, 1)
            self.assertEqual(item.plano_manual, plano)

            self.assertEqual(
                etapa_manual(item)["texto"],
                "Primeira mensagem personalizada",
            )

    def test_horario_comercial_invalido(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            config.segunda_sexta_inicio = time(8)
            config.segunda_sexta_fim = time(18)
            config.sabado_ativo = False
            config.domingo_ativo = False
            db.flush()

            fuso = ZoneInfo(config.fuso_horario)

            data = (
                datetime.now(fuso) + timedelta(days=7)
            ).replace(hour=3, minute=0, second=0, microsecond=0)

            self.assertEqual(
                validar_primeiro_envio_manual(config, data),
                (False, "horario_fora_do_periodo_permitido"),
            )

            item, motivo = self.criar_manual(
                db, lead, plano, data
            )

            self.assertIsNone(item)
            self.assertEqual(
                motivo, "horario_fora_do_periodo_permitido"
            )

    def test_duplicidade_pendente_e_pausada(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)
            data = datetime.now(timezone.utc) + timedelta(hours=2)

            item, motivo = self.criar_manual(
                db, lead, plano, data
            )
            self.assertEqual(motivo, "agendado")

            duplicado, motivo = self.criar_manual(
                db, lead, plano, data
            )
            self.assertIsNone(duplicado)
            self.assertEqual(
                motivo, "sequencia_ativa_ou_inconclusiva"
            )

            self.assertTrue(
                pausar_agendamento_followup(
                    db,
                    empresa_id=self.empresa,
                    agendamento_id=item.id,
                    operador_id=1,
                )[0]
            )

            duplicado, motivo = self.criar_manual(
                db, lead, plano, data
            )
            self.assertIsNone(duplicado)
            self.assertEqual(
                motivo, "sequencia_ativa_ou_inconclusiva"
            )

    def test_proxima_tentativa_personalizada(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            data = (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).replace(hour=12, minute=0, second=0, microsecond=0)

            item, motivo = self.criar_manual(
                db, lead, plano, data
            )
            self.assertEqual(motivo, "agendado")

            item.status = "enviado"
            item.enviado_em = data
            db.flush()

            proximo, motivo = criar_proxima_manual(
                db, item, data
            )

            self.assertEqual(
                motivo, "proximo_agendamento_criado"
            )
            self.assertIsNotNone(proximo)
            self.assertEqual(proximo.numero_tentativa, 2)
            self.assertEqual(proximo.sequencia_id, item.sequencia_id)
            self.assertEqual(proximo.conexao_manual_id, conexao.id)
            self.assertEqual(
                proximo.agendado_para - data,
                timedelta(minutes=40),
            )
            self.assertEqual(
                etapa_manual(proximo)["texto"],
                "Segunda mensagem personalizada",
            )

            proximo.status = "enviado"
            proximo.enviado_em = proximo.agendado_para
            db.flush()

            terceiro, motivo = criar_proxima_manual(
                db, proximo, proximo.enviado_em
            )

            self.assertIsNone(terceiro)
            self.assertEqual(
                motivo, "limite_tentativas_atingido"
            )

    def test_manual_cliente_sem_conversa(self):
        from unittest.mock import patch
        from app.models.models import Cliente, Conversa
        from app.services.followup_consulta_destinatario_service import (
            consultar_destinatario_followup,
        )

        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            cliente = Cliente(
                empresa_id=self.empresa,
                nome="Cliente antigo teste",
                telefone="5585999990001",
            )
            db.add(cliente)
            db.flush()

            lead.cliente_id = cliente.id
            lead.conversa_id = None
            lead.status = "Ganho"
            db.flush()

            quantidade = db.query(Conversa).filter_by(
                empresa_id=self.empresa,
            ).count()

            with patch(
                "app.services.central_whatsapp_contatos.identificar_telefone_waha",
                return_value="5585999990001@c.us",
            ) as identificar:

                item, motivo = criar_agendamento_manual(
                    db,
                    empresa_id=self.empresa,
                    lead_id=lead.id,
                    operador_id=1,
                    plano=plano,
                    somente_consulta=True,
                )

                self.assertIsNone(item)
                self.assertEqual(motivo, "elegivel_manual")
                identificar.assert_not_called()

                self.assertEqual(
                    db.query(Conversa).filter_by(
                        empresa_id=self.empresa,
                    ).count(),
                    quantidade,
                )

                item, motivo = self.criar_manual(
                    db, lead, plano,
                    datetime.now(timezone.utc) + timedelta(hours=2),
                )

                self.assertEqual(motivo, "agendado")
                self.assertIsNotNone(item)

                identificar.assert_called_once_with(
                    conexao.sessao_waha, cliente.telefone,
                )

            conversa = db.query(Conversa).filter_by(
                id=item.conversa_id,
                empresa_id=self.empresa,
            ).one()

            self.assertEqual(conversa.cliente_id, cliente.id)
            self.assertEqual(conversa.conexao_canal_id, conexao.id)
            self.assertEqual(item.conexao_manual_id, conexao.id)
            self.assertIsNone(lead.conversa_id)

            self.assertEqual(
                consultar_destinatario_followup(
                    db,
                    empresa_id=self.empresa,
                    agendamento_id=item.id,
                ),
                ("5585999990001@c.us", "destinatario_validado"),
            )

    def test_manual_preserva_conversa_original(self):
        from unittest.mock import patch
        from app.models.models import Cliente, Conversa

        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            original = db.query(Conversa).filter_by(
                id=lead.conversa_id,
                empresa_id=self.empresa,
            ).one()

            cliente = Cliente(
                empresa_id=self.empresa,
                nome="Cliente com historico",
                telefone="5585999990002",
            )
            db.add(cliente)
            db.flush()

            lead.cliente_id = cliente.id
            original.cliente_id = cliente.id
            original.conexao_canal_id = None
            original_id = original.id
            db.flush()

            with patch(
                "app.services.central_whatsapp_contatos.identificar_telefone_waha",
                return_value="5585999990002@c.us",
            ):
                item, motivo = self.criar_manual(
                    db, lead, plano,
                    datetime.now(timezone.utc) + timedelta(hours=2),
                )

            self.assertEqual(motivo, "agendado")
            self.assertIsNotNone(item)
            self.assertNotEqual(item.conversa_id, original_id)
            self.assertEqual(lead.conversa_id, original_id)
            self.assertIsNone(original.conexao_canal_id)
            self.assertEqual(item.conexao_manual_id, conexao.id)


    def test_manual_duplicidade_mesmo_cliente(self):
        from unittest.mock import patch
        from app.models.models import Cliente

        with self.sessoes() as db:
            lead1, conexao, config, plano = self.preparar_manual(db)

            cliente = Cliente(
                empresa_id=self.empresa,
                nome="Cliente duplicidade teste",
                telefone="5585999990003",
            )
            db.add(cliente)
            db.flush()

            lead1.cliente_id = cliente.id
            lead1.conversa_id = None

            lead2 = self.nova_lead(
                db,
                anuncio=False,
                conexao_canal_id=conexao.id,
            )

            lead2.cliente_id = cliente.id
            lead2.conversa_id = None
            lead2.especialista_id = lead1.especialista_id
            db.flush()

            data = datetime.now(timezone.utc) + timedelta(hours=2)

            with patch(
                "app.services.central_whatsapp_contatos.identificar_telefone_waha",
                return_value="5585999990003@c.us",
            ) as identificar:

                item1, motivo1 = self.criar_manual(
                    db, lead1, plano, data,
                )

                self.assertEqual(motivo1, "agendado")
                self.assertIsNotNone(item1)

                db.flush()

                item2, motivo2 = self.criar_manual(
                    db, lead2, plano, data,
                )

                self.assertIsNone(item2)
                self.assertEqual(
                    motivo2,
                    "sequencia_ativa_ou_inconclusiva",
                )

                identificar.assert_called_once()


    def test_manual_selecao_conexao_comercial(self):
        from app.models.models import ConexaoCanal
        from app.services.followup_manual import (
            listar_conexoes_comerciais_manual,
            selecionar_conexao_comercial_manual,
        )

        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            responsavel = lead.especialista_id

            def nova_conexao(nome, institucional=False):
                item = ConexaoCanal(
                    empresa_id=self.empresa,
                    especialista_id=responsavel,
                    provedor="waha",
                    canal="whatsapp",
                    ativo=True,
                    operacao_suspensa=False,
                    pareamento_waha_pendente=False,
                    sofia_institucional=institucional,
                    nome_conexao=nome,
                    sessao_waha=nome,
                )
                db.add(item)
                db.flush()
                return item

            segunda = nova_conexao("comercial-teste-2")
            sofia = nova_conexao("sofia-teste", True)
            suspensa = nova_conexao("suspensa-teste")
            suspensa.operacao_suspensa = True
            db.flush()

            opcoes = listar_conexoes_comerciais_manual(
                db,
                empresa_id=self.empresa,
                especialista_id=responsavel,
            )

            self.assertEqual(
                {c.id for c in opcoes},
                {conexao.id, segunda.id},
            )

            item, motivo = selecionar_conexao_comercial_manual(
                db,
                empresa_id=self.empresa,
                especialista_id=responsavel,
            )

            self.assertIsNone(item)
            self.assertEqual(motivo, "selecionar_conexao_comercial")

            item, motivo = selecionar_conexao_comercial_manual(
                db,
                empresa_id=self.empresa,
                especialista_id=responsavel,
                conexao_id=segunda.id,
            )

            self.assertEqual(item.id, segunda.id)
            self.assertEqual(motivo, "conexao_comercial_validada")

            for bloqueada in (sofia.id, suspensa.id, 2147483647):
                item, motivo = selecionar_conexao_comercial_manual(
                    db,
                    empresa_id=self.empresa,
                    especialista_id=responsavel,
                    conexao_id=bloqueada,
                )

                self.assertIsNone(item)
                self.assertEqual(
                    motivo,
                    "conexao_comercial_nao_autorizada",
                )


    def test_manual_agendamentos_concorrentes(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from sqlalchemy.orm import sessionmaker
        from app.models.models import (
            Empresa, Cliente, Mensagem, FollowupModeloMensagem,
        )
        from unittest.mock import patch

        sessoes = sessionmaker(
            bind=self.engine, autoflush=False
        )

        with sessoes.begin() as db:
            empresa_id = self.criar_empresa(db)

        def limpar():
            with sessoes.begin() as db:
                for modelo in (
                    FollowupAgendamento,
                    Mensagem,
                    base.Lead,
                    Conversa,
                    Cliente,
                    ConexaoCanal,
                    Especialista,
                    FollowupModeloMensagem,
                    FollowupConfiguracao,
                ):
                    db.query(modelo).filter_by(
                        empresa_id=empresa_id
                    ).delete()

                db.query(Empresa).filter_by(
                    id=empresa_id
                ).delete()

        self.addCleanup(limpar)

        empresa_anterior = self.empresa

        try:
            self.empresa = empresa_id

            with sessoes.begin() as db:
                lead1, conexao, config, plano = self.preparar_manual(db)

                cliente = Cliente(
                    empresa_id=empresa_id,
                    nome="Cliente concorrencia",
                    telefone="5585999990004",
                )

                db.add(cliente)
                db.flush()

                lead2 = self.nova_lead(
                    db,
                    anuncio=False,
                    conexao_canal_id=conexao.id,
                )

                for lead in (lead1, lead2):
                    lead.cliente_id = cliente.id
                    lead.especialista_id = conexao.especialista_id
                    lead.conversa_id = None

                ids = [lead1.id, lead2.id]

                db.flush()

        finally:
            self.empresa = empresa_anterior

        inicio = Barrier(2, timeout=10)

        data = (
            datetime.now(timezone.utc) + timedelta(days=1)
        ).replace(hour=12, minute=0, second=0, microsecond=0)

        def agendar(lead_id):
            with sessoes.begin() as db:
                db.connection().exec_driver_sql(
                    "SET LOCAL lock_timeout = '10s'"
                )

                inicio.wait()

                item, motivo = criar_agendamento_manual(
                    db,
                    empresa_id=empresa_id,
                    lead_id=lead_id,
                    operador_id=1,
                    plano=plano,
                    primeiro_envio_em=data,
                )

                return motivo

        with patch(
            "app.services.central_whatsapp_contatos.identificar_telefone_waha",
            return_value="5585999990004@c.us",
        ):
            with ThreadPoolExecutor(max_workers=2) as workers:
                futuros = [
                    workers.submit(agendar, lead_id)
                    for lead_id in ids
                ]

                resultados = [
                    futuro.result(timeout=30)
                    for futuro in futuros
                ]

        self.assertCountEqual(
            resultados,
            ["agendado", "sequencia_ativa_ou_inconclusiva"],
        )

        with sessoes() as db:
            self.assertEqual(
                db.query(FollowupAgendamento).filter_by(
                    empresa_id=empresa_id
                ).count(),
                1,
            )


    def test_manual_isolamento_empresa(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            item, motivo = criar_agendamento_manual(
                db,
                empresa_id=self.outra_empresa,
                lead_id=lead.id,
                operador_id=1,
                plano=plano,
                primeiro_envio_em=(
                    datetime.now(timezone.utc) + timedelta(hours=2)
                ),
            )

            self.assertIsNone(item)
            self.assertEqual(motivo, "lead_sem_conversa_valida")

    def test_manual_resposta_em_outra_conversa(self):
        from app.models.models import Cliente
        from app.services.followup_processamento_service import (
            cancelar_followups_pendentes_por_resposta,
        )

        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            cliente = Cliente(
                empresa_id=self.empresa,
                nome="Cliente teste cancelamento",
                telefone="5585999990003",
            )

            db.add(cliente)
            db.flush()

            original = db.get(Conversa, lead.conversa_id)
            original.cliente_id = cliente.id
            lead.cliente_id = cliente.id

            outra = Conversa(
                empresa_id=self.empresa,
                cliente_id=cliente.id,
                especialista_id=lead.especialista_id,
                conexao_canal_id=conexao.id,
                canal="whatsapp",
                identificador="5585999990003@c.us",
                telefone="5585999990003",
                nome="Cliente teste cancelamento",
                etapa="inicio",
                status_atendimento="em_atendimento_humano",
                humano_assumiu=True,
                historico="",
            )

            db.add(outra)
            db.flush()

            data = (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).replace(hour=12, minute=0, second=0, microsecond=0)

            item, motivo = self.criar_manual(
                db, lead, plano, data
            )

            self.assertIsNotNone(item, motivo)

            db.flush()

            cancelados = cancelar_followups_pendentes_por_resposta(
                db,
                empresa_id=self.empresa,
                conversa_id=outra.id,
                modalidade="manual",
                resposta_em=item.entrada_lead_em - timedelta(seconds=1),
            )

            self.assertEqual(cancelados, 0)
            self.assertEqual(item.status, "pendente")

            item.status = "pausado"
            db.flush()

            cancelados = cancelar_followups_pendentes_por_resposta(
                db,
                empresa_id=self.empresa,
                conversa_id=outra.id,
                modalidade="manual",
                resposta_em=item.entrada_lead_em + timedelta(seconds=1),
            )

            self.assertEqual(cancelados, 1)
            self.assertEqual(item.status, "cancelado")
            self.assertIsNotNone(item.cancelado_em)



        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            item, motivo = criar_agendamento_manual(
                db,
                empresa_id=self.outra_empresa,
                lead_id=lead.id,
                operador_id=1,
                plano=plano,
                primeiro_envio_em=(
                    datetime.now(timezone.utc) + timedelta(hours=2)
                ),
            )

            self.assertIsNone(item)
            self.assertEqual(motivo, "lead_sem_conversa_valida")



from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.models.models import Empresa
from app.routes.followup_manual_api import router
from app.services.followup_dependencia_api import (
    exigir_usuario_api,
    obter_db_api,
)


class FollowupApiTest(unittest.TestCase):

    setUpClass = classmethod(
        base.FollowupAutomaticoTest.setUpClass.__func__
    )
    tearDownClass = classmethod(
        base.FollowupAutomaticoTest.tearDownClass.__func__
    )

    setUp = base.FollowupAutomaticoTest.setUp
    criar_empresa = base.FollowupAutomaticoTest.criar_empresa
    nova_lead = base.FollowupAutomaticoTest.nova_lead
    mensagem = base.FollowupAutomaticoTest.mensagem

    preparar_manual = FollowupManualTest.preparar_manual
    criar_manual = FollowupManualTest.criar_manual

    def preparar_api(self, db):
        for empresa_id in (self.empresa, self.outra_empresa):
            db.get(Empresa, empresa_id).status = "ativa"

        db.flush()

        app = FastAPI()
        app.include_router(router)

        self.identidade = {
            "nivel": "admin_empresa",
            "empresa_id": self.empresa,
            "usuario_id": 1,
        }

        app.dependency_overrides[exigir_usuario_api] = (
            lambda: self.identidade
        )

        app.dependency_overrides[obter_db_api] = lambda: db

        return TestClient(app)

    def test_api_cancelamento_lote(self):
        with self.sessoes() as db:
            ids = []

            for _ in range(2):
                lead, conexao, config, plano = self.preparar_manual(db)

                item, motivo = self.criar_manual(
                    db,
                    lead,
                    plano,
                    datetime.now(timezone.utc) + timedelta(hours=2),
                )

                self.assertEqual(motivo, "agendado")
                ids.append(item.id)

            db.commit()

            with self.preparar_api(db) as client:
                resposta = client.post(
                    "/api/followup/manual/cancelar",
                    json={
                        "empresa_id": self.empresa,
                        "agendamentos": ids + [ids[0]],
                    },
                )

                self.assertEqual(resposta.status_code, 200)

                resultados = resposta.json()["resultados"]

                self.assertEqual(len(resultados), 2)

                for resultado in resultados:
                    self.assertTrue(resultado["sucesso"])
                    self.assertEqual(
                        resultado["situacao"],
                        "agendamento_cancelado",
                    )

                for agendamento_id in ids:
                    item = db.get(
                        FollowupAgendamento, agendamento_id
                    )
                    db.refresh(item)

                    self.assertEqual(item.status, "cancelado")
                    self.assertEqual(
                        item.cancelado_por_usuario_id, 1
                    )

    def test_api_bloqueia_empresa_nao_autorizada(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)

            item, motivo = self.criar_manual(
                db,
                lead,
                plano,
                datetime.now(timezone.utc) + timedelta(hours=2),
            )

            self.assertEqual(motivo, "agendado")
            agendamento_id = item.id
            db.commit()

            with self.preparar_api(db) as client:
                self.identidade["empresa_id"] = self.outra_empresa

                resposta = client.post(
                    "/api/followup/manual/cancelar",
                    json={
                        "empresa_id": self.empresa,
                        "agendamentos": [agendamento_id],
                    },
                )

                self.assertEqual(resposta.status_code, 403)

                resposta = client.post(
                    "/api/followup/manual/cancelar",
                    json={
                        "empresa_id": self.outra_empresa,
                        "agendamentos": [agendamento_id],
                    },
                )

                self.assertEqual(resposta.status_code, 200)

                resultado = resposta.json()["resultados"][0]

                self.assertFalse(resultado["sucesso"])
                self.assertEqual(
                    resultado["situacao"],
                    "agendamento_nao_encontrado",
                )

                db.refresh(item)
                self.assertEqual(item.status, "pendente")

    def test_api_agendamento_personalizado_e_previsao(self):
        with self.sessoes() as db:
            lead, conexao, config, plano = self.preparar_manual(db)
            lead_id = lead.id

            data = (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).replace(hour=12, minute=0, second=0, microsecond=0)

            db.commit()

            with self.preparar_api(db) as client:
                previsao = client.post(
                    "/api/followup/manual/previsao",
                    json={
                        "empresa_id": self.empresa,
                        "intervalos": [180, 40],
                        "primeiro_envio_em": data.isoformat(),
                    },
                )

                self.assertEqual(previsao.status_code, 200)

                horarios = previsao.json()["horarios"]

                self.assertEqual(len(horarios), 2)

                self.assertEqual(
                    datetime.fromisoformat(
                        horarios[0].replace("Z", "+00:00")
                    ),
                    data,
                )

                self.assertEqual(
                    datetime.fromisoformat(
                        horarios[1].replace("Z", "+00:00")
                    ),
                    data + timedelta(minutes=40),
                )

                payload = {
                    "empresa_id": self.empresa,
                    "leads": [lead_id],
                    "etapas": [
                        {
                            "intervalo_minutos": 180,
                            "texto_confirmado": "Mensagem exclusiva API",
                        },
                        {
                            "intervalo_minutos": 40,
                            "texto_confirmado": "Segunda mensagem API",
                        },
                    ],
                    "contato_autorizado": False,
                    "primeiro_envio_em": data.isoformat(),
                }

                resposta = client.post(
                    "/api/followup/manual/agendar",
                    json=payload,
                )

                self.assertEqual(resposta.status_code, 422)

                payload["contato_autorizado"] = True

                resposta = client.post(
                    "/api/followup/manual/agendar",
                    json=payload,
                )

                self.assertEqual(resposta.status_code, 200)

                resultado = resposta.json()["resultados"][0]

                self.assertEqual(
                    resultado["situacao"], "agendado"
                )

                item = db.get(
                    FollowupAgendamento,
                    resultado["agendamento_id"],
                )

                self.assertEqual(item.agendado_para, data)

                self.assertEqual(
                    item.plano_manual[0]["texto"],
                    "Mensagem exclusiva API",
                )

                self.assertEqual(
                    item.plano_manual[0]["origem"],
                    "personalizada",
                )

                self.assertEqual(len(item.plano_manual), 2)

    def test_api_rejeita_cancelamento_invalido(self):
        with self.sessoes() as db:
            with self.preparar_api(db) as client:
                for ids in ([], [0], [-1], list(range(1, 502))):
                    resposta = client.post(
                        "/api/followup/manual/cancelar",
                        json={
                            "empresa_id": self.empresa,
                            "agendamentos": ids,
                        },
                    )

                    self.assertEqual(resposta.status_code, 422)



    def test_api_vendedor_carteira_e_gestor(self):
        self._validar_api_carteira_e_gestor("vendedor")

    def test_api_usuario_carteira_e_gestor(self):
        self._validar_api_carteira_e_gestor("usuario")

    def _validar_api_carteira_e_gestor(self, perfil):
        with self.sessoes() as db:
            lead_a, conexao_a, config, plano = self.preparar_manual(db)
            lead_b, conexao_b, _, _ = self.preparar_manual(db)

            from sqlalchemy import text

            def criar_vendedor(nome):
                return db.execute(
                    text("""
                        INSERT INTO usuarios (
                            empresa_id, nome, email,
                            senha_hash, nivel, status
                        )
                        VALUES (
                            :empresa_id, :nome, :email,
                            :senha_hash, :perfil, 'ativo'
                        )
                        RETURNING id
                    """),
                    {
                        "empresa_id": self.empresa,
                        "nome": nome,
                        "perfil": perfil,
                        "email": f"teste-{uuid4()}@example.invalid",
                        "senha_hash": "hash-ficticio-homologacao",
                    },
                ).scalar_one()

            vendedor_a = criar_vendedor("Vendedor A")
            vendedor_b = criar_vendedor("Vendedor B")

            for lead, conexao, vendedor in (
                (lead_a, conexao_a, vendedor_a),
                (lead_b, conexao_b, vendedor_b),
            ):
                especialista = db.query(Especialista).filter_by(
                    empresa_id=self.empresa,
                    usuario_id=vendedor,
                ).one()

                lead.especialista_id = especialista.id
                conexao.especialista_id = especialista.id

                conversa_vendedor = db.get(
                    Conversa, lead.conversa_id
                )
                conversa_vendedor.especialista_id = especialista.id

            db.flush()

            conversa = db.get(Conversa, lead_a.conversa_id)
            conversa.humano_assumiu = True

            id_a = lead_a.id
            id_b = lead_b.id
            conexao_a_id = conexao_a.id
            conexao_b_id = conexao_b.id

            data = (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).replace(hour=12, minute=0, second=0, microsecond=0)

            db.commit()

            with self.preparar_api(db) as client:
                self.identidade.update(
                    nivel=perfil, usuario_id=vendedor_a
                )

                resposta = client.post(
                    "/api/followup/manual/elegibilidade",
                    json={
                        "empresa_id": self.empresa,
                        "leads": [id_a, id_b],
                    },
                )

                self.assertEqual(resposta.status_code, 200, resposta.text)
                motivos = resposta.json()

                self.assertEqual(
                    motivos[str(id_a)], "elegivel_manual"
                )
                self.assertEqual(
                    motivos[str(id_b)], "cliente_fora_da_carteira"
                )

                resposta = client.post(
                    "/api/followup/manual/conexoes",
                    json={
                        "empresa_id": self.empresa,
                        "leads": [id_a, id_b],
                    },
                )

                self.assertEqual(
                    resposta.status_code, 200, resposta.text
                )

                conexoes = resposta.json()

                self.assertIn(str(id_a), conexoes)
                self.assertNotIn(str(id_b), conexoes)

                self.assertEqual(
                    {c["id"] for c in conexoes[str(id_a)]["conexoes"]},
                    {conexao_a_id},
                )

                resposta = client.post(
                    "/api/followup/manual/elegibilidade",
                    json={
                        "empresa_id": self.empresa,
                        "leads": [id_a],
                        "conexoes": {str(id_a): conexao_b_id},
                    },
                )

                self.assertEqual(
                    resposta.status_code, 200, resposta.text
                )

                self.assertEqual(
                    resposta.json()[str(id_a)],
                    "conexao_comercial_nao_autorizada",
                )

                payload = {
                    "empresa_id": self.empresa,
                    "leads": [id_a, id_b],
                    "etapas": [{
                        "intervalo_minutos": 180,
                        "texto_confirmado": "Teste carteira comercial",
                    }],
                    "contato_autorizado": True,
                    "primeiro_envio_em": data.isoformat(),
                }

                resposta = client.post(
                    "/api/followup/manual/agendar",
                    json=payload,
                )

                self.assertEqual(resposta.status_code, 200, resposta.text)

                resultados = {
                    r["lead_id"]: r
                    for r in resposta.json()["resultados"]
                }

                self.assertEqual(resultados[id_a]["situacao"], "agendado")
                self.assertIsNone(resultados[id_b]["agendamento_id"])

                agendamento_a = resultados[id_a]["agendamento_id"]
                item_a = db.get(FollowupAgendamento, agendamento_a)

                self.assertEqual(item_a.conexao_manual_id, conexao_a_id)
                self.assertEqual(item_a.operador_manual_id, vendedor_a)

                self.identidade.update(
                    nivel="admin_empresa", usuario_id=1
                )

                resposta = client.post(
                    "/api/followup/manual/conexoes",
                    json={
                        "empresa_id": self.empresa,
                        "leads": [id_a, id_b],
                    },
                )

                self.assertEqual(
                    resposta.status_code, 200, resposta.text
                )

                conexoes = resposta.json()

                self.assertEqual(
                    {c["id"] for c in conexoes[str(id_a)]["conexoes"]},
                    {conexao_a_id},
                )

                self.assertEqual(
                    {c["id"] for c in conexoes[str(id_b)]["conexoes"]},
                    {conexao_b_id},
                )

                payload["conexoes"] = {str(id_b): conexao_b_id}

                payload["leads"] = [id_b]

                resposta = client.post(
                    "/api/followup/manual/agendar",
                    json=payload,
                )

                self.assertEqual(resposta.status_code, 200, resposta.text)
                resultado = resposta.json()["resultados"][0]
                self.assertEqual(resultado["situacao"], "agendado")

                agendamento_b = resultado["agendamento_id"]
                item_b = db.get(FollowupAgendamento, agendamento_b)

                self.assertEqual(item_b.conexao_manual_id, conexao_b_id)

                self.identidade.update(
                    nivel=perfil, usuario_id=vendedor_a
                )

                resposta = client.post(
                    "/api/followup/manual/cancelar",
                    json={
                        "empresa_id": self.empresa,
                        "agendamentos": [agendamento_b],
                    },
                )

                if resposta.status_code == 200:
                    self.assertFalse(
                        resposta.json()["resultados"][0]["sucesso"]
                    )
                else:
                    self.assertEqual(resposta.status_code, 403)

                db.refresh(item_b)
                self.assertEqual(item_b.status, "pendente")

                nova_data = data + timedelta(days=7)

                for operacao in ("reagendar", "pausar", "retomar"):
                    payload_operacao = {
                        "empresa_id": self.empresa,
                        "agendamento_id": agendamento_b,
                    }

                    if operacao != "pausar":
                        payload_operacao["nova_data"] = nova_data.isoformat()

                    resposta = client.post(
                        f"/api/followup/manual/{operacao}",
                        json=payload_operacao,
                    )

                    self.assertEqual(
                        resposta.status_code, 403, resposta.text
                    )

                db.refresh(item_b)
                self.assertEqual(item_b.status, "pendente")
                self.assertEqual(item_b.agendado_para, data)

                for operacao, estado in (
                    ("reagendar", "pendente"),
                    ("pausar", "pausado"),
                    ("retomar", "pendente"),
                ):
                    payload_operacao = {
                        "empresa_id": self.empresa,
                        "agendamento_id": agendamento_a,
                    }

                    if operacao != "pausar":
                        payload_operacao["nova_data"] = nova_data.isoformat()

                    resposta = client.post(
                        f"/api/followup/manual/{operacao}",
                        json=payload_operacao,
                    )

                    self.assertEqual(
                        resposta.status_code, 200, resposta.text
                    )
                    self.assertTrue(
                        resposta.json()["sucesso"], resposta.text
                    )

                    db.refresh(item_a)
                    self.assertEqual(item_a.status, estado)
                    self.assertEqual(item_a.agendado_para, nova_data)


                resposta = client.post(
                    "/api/followup/manual/cancelar",
                    json={
                        "empresa_id": self.empresa,
                        "agendamentos": [agendamento_a],
                    },
                )

                self.assertEqual(resposta.status_code, 200, resposta.text)
                self.assertTrue(
                    resposta.json()["resultados"][0]["sucesso"]
                )

                db.refresh(item_a)
                self.assertEqual(item_a.status, "cancelado")


if __name__ == "__main__":
    unittest.main()
