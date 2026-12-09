import os
import unittest
from unittest.mock import Mock, patch

import requests

from app.services.central_whatsapp_midia import ErroHTTPArquivoWaha, baixar_midia_waha, enviar_midia_waha, validar_midia


class MidiaWhatsAppTest(unittest.TestCase):
    def test_application_mp4_e_video_apenas_com_extensao_e_assinatura_validas(self):
        self.assertEqual(validar_midia("video.mp4", "application/mp4", b"\x00\x00\x00\x18ftyp"), "video/mp4")
        with self.assertRaises(ValueError):
            validar_midia("video.mp4", "application/mp4", b"%PDF-1.7")

    def test_falhas_de_download_retentaveis_apenas_no_perfil_simplificado(self):
        with patch.dict(os.environ, {"DATABASE_URL": "sqlite://", "PYTHON_DOTENV_DISABLED": "1"}):
            from app.services import central_whatsapp_midia_entrada as entrada
        registro = Mock(tipo="midia", midia_url=None, conexao_canal_id=None)
        parametros = {
            "registro": registro, "empresa_id": 1, "sessao": "default", "mensagem_id": "teste",
            "payload": {"media": {"url": "https://waha.invalid/api/files/teste.pdf"}},
        }
        temporarias = (
            requests.Timeout(), requests.ConnectionError(), requests.exceptions.ChunkedEncodingError(),
            *(ErroHTTPArquivoWaha(status) for status in (408, 429, 500, 502, 503, 504)),
        )
        definitivas = (
            requests.exceptions.SSLError(), ValueError("formato inválido"),
            *(ErroHTTPArquivoWaha(status) for status in (302, 401, 403, 404, 410)),
        )
        with patch.object(entrada, "baixar_midia_waha") as download, patch.object(entrada, "guardar_midia") as guardar:
            for erro, esperado in (
                *((falha, entrada.FALHA_TEMPORARIA_MIDIA) for falha in temporarias),
                *((falha, "arquivo_indisponivel") for falha in definitivas),
            ):
                with self.subTest(erro=type(erro), status=getattr(erro, "status", None)):
                    download.side_effect = erro
                    self.assertEqual(entrada.anexar_midia_waha(Mock(), **parametros), "arquivo_indisponivel")
                    self.assertEqual(
                        entrada.anexar_midia_waha(Mock(), **parametros, permitir_retentativa=True), esperado,
                    )
            guardar.assert_not_called()

    def test_noweb_baixa_oga_com_id_individual_na_sessao_correta(self):
        id_individual = "A" * 32
        mensagem_id = f"false_5511999900111@c.us_{id_individual}"
        caminho = f"/api/files/sessao-teste/{id_individual}.oga"
        dados = b"OggS" + bytes(24) + b"OpusHead"
        ambiente = {"WAHA_API_URL": "http://waha.invalido", "WAHA_API_KEY": "ficticia"}
        with patch.dict(os.environ, ambiente), patch("app.services.central_whatsapp_midia.requests.get") as get:
            resposta = get.return_value.__enter__.return_value
            resposta.status_code = 200
            resposta.iter_content.return_value = [dados]
            for invalido in (
                f"/api/files/outra/{id_individual}.oga",
                f"/api/files/{id_individual}.oga",
                f"/api/files/sessao-teste/{id_individual[:-1]}.oga",
                f"/api/files/sessao-teste/X{id_individual}.oga",
                "/api/files/sessao-teste/5511999900111@c.us.oga",
            ):
                with self.subTest(caminho=invalido), self.assertRaisesRegex(ValueError, "^arquivo_waha_divergente$"):
                    baixar_midia_waha(
                        {"mimetype": "audio/ogg", "url": "http://evento.invalido" + invalido},
                        sessao="sessao-teste", mensagem_id=mensagem_id,
                    )
            get.assert_not_called()

            resultado = baixar_midia_waha(
                {"mimetype": "audio/ogg", "url": "http://evento.invalido" + caminho},
                sessao="sessao-teste", mensagem_id=mensagem_id,
            )
            self.assertEqual(resultado, ("anexo.ogg", "audio/ogg", dados))
            self.assertEqual(get.call_args.args[0], "http://waha.invalido" + caminho)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_rejeita_travessia_sessao_e_arquivo_alheio(self):
        with patch("app.services.central_whatsapp_midia.requests.get") as get:
            for caminho in (
                "/api/files/outra/mensagem.pdf", "/api/files/outro.pdf",
                "/api/files/%2e%2e/mensagem.pdf", "/admin/mensagem.pdf",
            ):
                with self.subTest(caminho=caminho), self.assertRaises(ValueError):
                    baixar_midia_waha(
                        {"mimetype": "application/pdf", "url": "http://waha.invalido" + caminho},
                        sessao="sessao-teste", mensagem_id="mensagem",
                    )
            get.assert_not_called()

    def test_busca_somente_na_origem_configurada_e_sem_redirecionamento(self):
        ambiente = {"WAHA_API_URL": "http://waha.invalido", "WAHA_API_KEY": "ficticia"}
        with (
            patch.dict(os.environ, ambiente),
            patch("app.services.central_whatsapp_midia.requests.get") as get,
        ):
            resposta = get.return_value.__enter__.return_value
            resposta.status_code = 200
            resposta.iter_content.return_value = [b"%PDF-", b"1.7"]
            resultado = baixar_midia_waha({
                "mimetype": "application/pdf", "url": "http://169.254.169.254/api/files/mensagem.pdf",
            }, sessao="sessao-teste", mensagem_id="mensagem")
            self.assertEqual(resultado, ("anexo.pdf", "application/pdf", b"%PDF-1.7"))
            self.assertEqual(get.call_args.args[0], "http://waha.invalido/api/files/mensagem.pdf")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_rota_waha_por_formato_e_falha_inconclusiva(self):
        formatos = (
            ("image/jpeg", "a.jpg", b"\xff\xd8\xff", "sendImage"),
            ("image/png", "a.png", b"\x89PNG\r\n\x1a\n", "sendImage"),
            ("audio/ogg", "a.ogg", b"OggS" + bytes(24) + b"OpusHead", "sendVoice"),
            ("video/mp4", "a.mp4", bytes(4) + b"ftyp", "sendVideo"),
            ("application/pdf", "a.pdf", b"%PDF-1.7", "sendFile"),
        )
        with (
            patch.dict(os.environ, {"WAHA_API_KEY": "ficticia"}),
            patch("app.services.central_whatsapp_midia.requests.post") as post,
        ):
            post.return_value = Mock(status_code=502)
            for mime, nome, dados, rota in formatos:
                with self.subTest(mime=mime):
                    self.assertEqual(validar_midia(nome, mime, dados), mime)
                    self.assertEqual(enviar_midia_waha(
                        "sessao-teste", "123@c.us", "", nome=nome, mime=mime, dados=dados,
                    ), (False, "timeout_envio_inconclusivo", None))
                    self.assertTrue(post.call_args.args[0].endswith("/api/" + rota))
                    self.assertEqual(post.call_args.kwargs["json"]["session"], "sessao-teste")
                    self.assertFalse(post.call_args.kwargs["allow_redirects"])


    def test_conversao_de_voz_exclusiva_do_gows(self):
        formatos = (
            ("audio/ogg", "voz.ogg", b"OggS" + bytes(24) + b"OpusHead"),
            ("image/jpeg", "foto.jpg", b"\xff\xd8\xff"),
            ("video/mp4", "video.mp4", bytes(4) + b"ftyp"),
            ("application/pdf", "arquivo.pdf", b"%PDF-1.7"),
        )

        with (
            patch("app.services.central_whatsapp_midia.resolver_waha") as resolver,
            patch("app.services.central_whatsapp_midia.requests.post") as post,
        ):
            post.return_value = Mock(status_code=201)
            post.return_value.json.return_value = {
                "id": "true_123@c.us_TESTE"
            }

            for engine in ("GOWS", "WEBJS", "NOWEB", None):
                resolver.return_value = Mock(
                    engine=engine,
                    origem="http://waha.invalido",
                    sessao="default",
                    chave_api="ficticia",
                    headers={"X-Api-Key": "ficticia"},
                )

                for mime, nome, dados in formatos:
                    with self.subTest(engine=engine, mime=mime):
                        resultado = enviar_midia_waha(
                            "sessao-teste", "123@c.us", "",
                            nome=nome, mime=mime, dados=dados,
                        )

                        self.assertTrue(resultado[0])
                        corpo = post.call_args.kwargs["json"]

                        if engine == "GOWS" and mime == "audio/ogg":
                            self.assertIs(corpo.get("convert"), True)
                        else:
                            self.assertNotIn("convert", corpo)
