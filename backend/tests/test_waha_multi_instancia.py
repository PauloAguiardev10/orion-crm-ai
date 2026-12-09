import hashlib
import hmac
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from app.services.followup_transporte_waha import transportar_mensagem_waha
from app.services.waha_destino import ConfiguracaoWahaInvalida, alias_waha, resolver_waha
from app.services.waha_gestao_transporte import ErroGestaoWaha, TransporteGestaoWaha


def configuracao_waha(sessoes):
    ambiente = {}
    instancias = {}
    for instancia, fisicas in sessoes.items():
        api, webhook = f"TEST_API_{instancia}", f"TEST_HMAC_{instancia}"
        ambiente[api], ambiente[webhook] = f"api-{instancia}", f"hmac-{instancia}"
        instancias[instancia] = {
            "origem": f"http://{instancia}.orion.invalid:3000",
            "api_key_env": api, "hmac_env": webhook, "sessoes": fisicas,
            "engine": "NOWEB",
        }
    ambiente["ORION_WAHA_INSTANCIAS"] = json.dumps(instancias)
    return ambiente


class WahaMultiInstanciaTest(unittest.TestCase):
    def setUp(self):
        self.a = alias_waha("a", "default")
        self.b = alias_waha("b", "default")
        self.enterContext(patch.dict(os.environ, {
            **configuracao_waha({"a": ["default", "outra"], "b": ["default"]}),
            "WAHA_API_URL": "http://legado.orion.invalid",
            "WAHA_API_KEY": "api-legada", "WAHA_WEBHOOK_HMAC_KEY": "hmac-legado",
        }))

    def test_duas_default_e_legado_seguem_destinos_distintos(self):
        with patch("app.services.followup_transporte_waha.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"id": "id-enviado"}
            for sessao in (self.a, self.b, "default"):
                self.assertTrue(transportar_mensagem_waha(sessao, "123@lid", "teste")[0])
            for chamada, host, chave in zip(
                post.call_args_list, ("a.orion.invalid:3000", "b.orion.invalid:3000", "legado.orion.invalid"),
                ("api-a", "api-b", "api-legada"),
            ):
                self.assertEqual(chamada.args[0], f"http://{host}/api/sendText")
                self.assertEqual(chamada.kwargs["json"]["session"], "default")
                self.assertEqual(chamada.kwargs["headers"], {"X-Api-Key": chave})
                self.assertFalse(chamada.kwargs["allow_redirects"])

    def test_gows_configura_storage_hmac_e_verifica_perfil(self):
        cadastro = json.loads(os.environ["ORION_WAHA_INSTANCIAS"])
        cadastro["a"]["engine"] = "GOWS"
        transporte = TransporteGestaoWaha(self.a, noweb_simplificado=True)
        with patch.dict(os.environ, {
            "ORION_WAHA_INSTANCIAS": json.dumps(cadastro),
            "ORION_WAHA_WEBHOOK_URL": "https://orion.invalid/webhook/waha",
        }), patch.object(transporte, "_requisitar", return_value={"engine": "GOWS"}) as req:
            transporte.criar(self.a)
            config = req.call_args.kwargs["corpo"]["config"]
            self.assertNotIn("noweb", config)
            self.assertEqual(config["gows"]["storage"], dict.fromkeys(("messages", "chats", "groups", "labels", "contacts"), False))
            self.assertEqual(config["webhooks"][0]["hmac"]["key"], "hmac-a")
            req.return_value = {"name": "default", "status": "STOPPED", "config": config}
            self.assertEqual(transporte.consultar(self.a)["estado"], "STOPPED")
            config["gows"]["storage"]["contacts"] = True
            with self.assertRaisesRegex(ErroGestaoWaha, "perfil_gows_divergente"):
                transporte.consultar(self.a)

    def test_identidade_gows_correlaciona_pn_lid_sem_usar_nome_do_operador(self):
        from app.services.central_whatsapp_identidade import identidade_contato_waha

        lid, pn = "123456789@lid", "5511999990000"
        dados = {"Chat": lid, "ID": "ABC", "IsFromMe": False, "IsGroup": False,
                 "SenderAlt": pn + "@s.whatsapp.net", "PushName": "Contato", "RecipientAlt": ""}
        evento = {"fromMe": False, "_data": {"Info": dados}}
        identidade = identidade_contato_waha(evento, lid, f"false_{lid}_ABC", motor="GOWS")
        self.assertEqual((identidade.nome, identidade.telefone, identidade.chat_alternativo), ("Contato", pn, pn + "@c.us"))
        dados.update(IsFromMe=True, RecipientAlt=pn + "@s.whatsapp.net", PushName="Operador")
        evento["fromMe"] = True
        identidade = identidade_contato_waha(evento, lid, f"true_{lid}_ABC", motor="GOWS", saida=True)
        self.assertEqual((identidade.nome, identidade.telefone), (None, pn))
        identidade = identidade_contato_waha(evento, lid, f"true_{lid}_OUTRO", motor="GOWS", saida=True)
        self.assertIsNone(identidade.telefone)

    def test_sem_configuracao_nao_cai_no_legado(self):
        os.environ.pop("TEST_API_a")
        with patch("app.services.followup_transporte_waha.requests.post") as post:
            self.assertEqual(transportar_mensagem_waha(self.a, "123@lid", "teste"),
                             (False, "falha_envio", None))
            post.assert_not_called()
        with self.assertRaises(ConfiguracaoWahaInvalida):
            resolver_waha(alias_waha("b", "nao_provisionada"))

    def test_gestao_rejeita_sessao_preexistente_sem_vinculo_e_roteia_qr(self):
        transporte = TransporteGestaoWaha(self.a)
        with patch.object(transporte, "_requisitar") as requisitar:
            requisitar.return_value = {"name": "default", "status": "WORKING"}
            with self.assertRaises(ErroGestaoWaha):
                transporte.consultar(self.a)
            requisitar.return_value["config"] = {"metadata": {"orionSessao": self.a}}
            self.assertEqual(transporte.consultar(self.a)["estado"], "WORKING")
            transporte.qr(self.a)
            requisitar.assert_called_with("GET", "/api/default/auth/qr", imagem=True)
            with self.assertRaises(ErroGestaoWaha):
                transporte.qr(self.b)

    def test_criacao_noweb_simplificada_confirma_motor_e_mantem_webhook_da_instancia(self):
        transporte = TransporteGestaoWaha(self.a, noweb_simplificado=True)
        with patch.dict(os.environ, {"ORION_WAHA_WEBHOOK_URL": "https://orion.invalid/webhook/waha"}), patch.object(
            transporte, "_requisitar", return_value={"engine": "NOWEB"},
        ) as requisitar:
            transporte.criar(self.a)
            primeira, segunda = requisitar.call_args_list
            self.assertEqual(primeira, call("GET", "/api/version"))
            self.assertEqual(segunda.args, ("POST", "/api/sessions"))
            corpo = segunda.kwargs["corpo"]
            self.assertEqual(corpo["name"], "default")
            self.assertIs(corpo["start"], False)
            config = corpo["config"]
            self.assertEqual(config["metadata"], {"orionSessao": self.a})
            self.assertEqual(config["noweb"]["store"], {"enabled": False, "fullSync": False})
            hook, = config["webhooks"]
            self.assertEqual(hook["url"], "https://orion.invalid/webhook/waha/a")
            self.assertEqual(hook["hmac"], {"key": "hmac-a"})
            self.assertIn("message.ack", hook["events"])
            self.assertEqual(hook["retries"], {"policy": "linear", "delaySeconds": 2, "attempts": 4})
            requisitar.reset_mock()
            requisitar.return_value = {"engine": "WEBJS"}
            with self.assertRaisesRegex(ErroGestaoWaha, "motor_noweb_divergente"):
                transporte.criar(self.a)
            requisitar.assert_called_once_with("GET", "/api/version")

    def test_sessao_existente_mantem_configuracao_anterior(self):
        with patch.dict(os.environ, {"ORION_WAHA_WEBHOOK_URL": "https://orion.invalid/webhook/waha"}), patch.object(
            TransporteGestaoWaha, "_requisitar",
        ) as requisitar:
            TransporteGestaoWaha(self.a).criar(self.a)
        self.assertEqual(requisitar.call_count, 1)
        config = requisitar.call_args.kwargs["corpo"]["config"]
        self.assertEqual(config["noweb"]["store"], {"enabled": True, "fullSync": True})
        self.assertNotIn("retries", config["webhooks"][0])

    def test_consulta_noweb_rejeita_store_ou_fullsync_e_preserva_perfil_existente(self):
        dados = {"name": "default", "status": "STOPPED", "config": {
            "metadata": {"orionSessao": self.a},
            "noweb": {"store": {"enabled": False, "fullSync": False}},
        }}
        transporte = TransporteGestaoWaha(self.a, noweb_simplificado=True)
        with patch.object(TransporteGestaoWaha, "_requisitar", return_value=dados):
            self.assertEqual(transporte.consultar(self.a)["estado"], "STOPPED")
            for chave in ("enabled", "fullSync"):
                store = dados["config"]["noweb"]["store"]
                store[chave] = True
                with self.assertRaisesRegex(ErroGestaoWaha, "perfil_noweb_divergente"):
                    transporte.consultar(self.a)
                self.assertEqual(TransporteGestaoWaha(self.a).consultar(self.a)["estado"], "STOPPED")
                store[chave] = False

    def test_reserva_nova_pula_webjs_e_grava_modo_simplificado(self):
        with patch.dict(os.environ, {"DATABASE_URL": "sqlite://", "PYTHON_DOTENV_DISABLED": "1"}):
            from app.services import waha_gestao_conexoes as gestao

        ambiente = configuracao_waha({"a": ["default"], "b": ["default"]})
        cadastro = json.loads(ambiente["ORION_WAHA_INSTANCIAS"])
        cadastro["a"]["engine"] = "WEBJS"
        ambiente["ORION_WAHA_INSTANCIAS"] = json.dumps(cadastro)
        db = Mock()
        vagas = Mock()
        vagas.scalars.return_value.all.return_value = [self.a, self.b]
        reserva = Mock()
        reserva.scalar_one_or_none.return_value = self.b
        db.execute.side_effect = [vagas, reserva, None]
        with patch.dict(os.environ, ambiente), patch.object(
            gestao, "plano_conexoes", return_value=("LITE", 1),
        ), patch.object(gestao, "contar_conexoes_comerciais", return_value=0):
            conexao = gestao.cadastrar_conexao(db, {"empresa_id": 9}, {
                "nome_conexao": "Comercial", "especialista_id": None, "sofia_ativa": False,
            })
        self.assertEqual(conexao.empresa_id, 9)
        self.assertEqual(conexao.sessao_waha, self.b)
        self.assertTrue(conexao.noweb_simplificado)
        self.assertEqual(db.execute.call_args_list[1].args[1], {"sessao": self.b})

    def test_conexao_simplificada_nao_enfileira_nem_importa_historico(self):
        with patch.dict(os.environ, {"DATABASE_URL": "sqlite://", "PYTHON_DOTENV_DISABLED": "1"}):
            from app.services.central_whatsapp_historico_noweb import sincronizar_conversa_noweb
            from app.services.central_whatsapp_sync import agendar_sincronizacao

        conexao = SimpleNamespace(noweb_simplificado=True, sessao_waha=self.a)
        db = Mock()
        with patch("app.services.central_whatsapp_sync.escopo_conexao") as escopo:
            agendar_sincronizacao(db, conexao, antecipar=True)
            escopo.assert_not_called()
        with self.assertRaisesRegex(ValueError, "historico_noweb_desativado"):
            sincronizar_conversa_noweb(db, conexao, 10)
        self.assertEqual(db.mock_calls, [])

    def test_gestao_cria_pareia_e_confirma_sem_enfileirar_historico(self):
        with patch.dict(os.environ, {"DATABASE_URL": "sqlite://", "PYTHON_DOTENV_DISABLED": "1"}):
            from app.routes import central_whatsapp_api as api

        conexao = SimpleNamespace(
            sessao_waha=self.a, noweb_simplificado=True, operacao_suspensa=True,
            pareamento_waha_pendente=False, ativo=True, gerenciada_crm=True, sofia_institucional=False,
        )
        db = Mock()
        identidade = {"empresa_id": 9}
        with patch.object(api, "obter_conexao", return_value=conexao), patch.object(
            api, "TransporteGestaoWaha",
        ) as classe, patch.object(api, "confirmar_numero_waha") as confirmar, patch.dict(
            os.environ, {"ORION_WAHA_HISTORICO_ATIVO": "1"},
        ), patch("app.services.central_whatsapp_sync.agendar_sincronizacao") as agenda:
            transporte = classe.return_value
            estado_pareado = {"estado": "WORKING", "numero": "12345678901"}
            transporte.consultar.side_effect = [
                ErroGestaoWaha("recurso_waha_indisponivel", 404), {"estado": "STOPPED"}, estado_pareado,
            ]
            self.assertEqual(api.conectar_sessao_waha(12, identidade, db)["situacao"], "conexao_solicitada")
            self.assertTrue(conexao.pareamento_waha_pendente)
            self.assertEqual(transporte.mock_calls, [
                call.consultar(self.a), call.criar(self.a), call.consultar(self.a), call.iniciar(self.a),
            ])
            self.assertEqual(api.confirmar_pareamento_waha(12, identidade, db)["situacao"], "numero_confirmado")
            confirmar.assert_called_once_with(db, conexao, estado_pareado)
            self.assertEqual(classe.call_args_list, [call(self.a, noweb_simplificado=True)] * 2)
            agenda.assert_not_called()

    def test_voz_usa_a_instancia_do_anexo(self):
        from app.services.central_whatsapp_midia import enviar_midia_waha

        with patch("app.services.central_whatsapp_midia.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"id": "voz-enviada"}
            self.assertTrue(enviar_midia_waha(
                self.b, "123@lid", "", nome="voz.ogg", mime="audio/ogg", dados=b"ogg-simulado",
            )[0])
            chamada = post.call_args
            self.assertEqual(chamada.args[0], "http://b.orion.invalid:3000/api/sendVoice")
            self.assertEqual(chamada.kwargs["headers"], {"X-Api-Key": "api-b"})
            self.assertEqual(chamada.kwargs["json"]["session"], "default")

    def test_webhook_assina_origem_e_entrega_alias_ao_fluxo_incluindo_ack(self):
        from fastapi.testclient import TestClient
        with patch.dict(os.environ, {
            "DATABASE_URL": "sqlite://", "PYTHON_DOTENV_DISABLED": "1",
            "OPENAI_API_KEY": "chave-ficticia",
        }):
            import main

        evento = {"event": "message.ack", "session": "default", "payload": {"ack": 2}}
        corpo = json.dumps(evento).encode()
        assinatura = hmac.new(b"hmac-a", corpo, hashlib.sha512).hexdigest()
        headers = {"Content-Type": "application/json", "X-Webhook-Hmac-Algorithm": "sha512",
                   "X-Webhook-Hmac": assinatura}
        with TestClient(main.app) as client, patch.object(
            main, "processar_webhook_waha", return_value={"status": "processado"},
        ) as processar:
            self.assertEqual(client.post("/webhook/waha/b", content=corpo, headers=headers).status_code, 401)
            processar.assert_not_called()
            self.assertEqual(client.post("/webhook/waha/a", content=corpo, headers=headers).status_code, 200)
            processar.assert_called_once_with({**evento, "session": self.a}, True)

    def test_saida_da_sofia_usa_a_instancia_e_nao_redireciona(self):
        with patch.dict(os.environ, {
            "DATABASE_URL": "sqlite://", "PYTHON_DOTENV_DISABLED": "1",
            "OPENAI_API_KEY": "chave-ficticia",
        }):
            import main

        with patch.object(main.requests, "post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"id": "id-sofia"}
            self.assertEqual(main.enviar_texto_waha(self.a, "123@lid", "teste", {}),
                             (True, None, "id-sofia"))
            self.assertEqual(post.call_args.args[0], "http://a.orion.invalid:3000/api/sendText")
            self.assertEqual(post.call_args.kwargs["json"]["session"], "default")
            self.assertEqual(post.call_args.kwargs["headers"], {"X-Api-Key": "api-a"})
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
