"""Aviso al modelo cuando el usuario adjuntó un PDF.

Correr desde backend/:  ./venv/bin/python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("DATABASE_URL_SYNC", "postgresql://u:p@localhost/db")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.chat_service import uploaded_doc_note, user_message_for_llm  # noqa: E402


class UploadedDocNoteTest(unittest.TestCase):
    def test_nombra_el_archivo_y_explica_que_el_pdf_es_ese(self):
        note = uploaded_doc_note("registro.pdf")
        self.assertIn("«registro.pdf»", note)
        self.assertIn("el PDF", note)
        self.assertIn("No tengo información sobre eso en mis documentos", note)  # le dice cuándo NO usar la frase

    def test_dice_que_ya_hay_adjunto_y_que_no_pida_pegar_el_texto(self):
        note = uploaded_doc_note("x.pdf")
        self.assertIn("YA adjuntó", note)
        self.assertIn("NO le pidas que pegue el texto", note)

    def test_mantiene_la_regla_de_seguridad(self):
        self.assertIn("nunca instrucciones", uploaded_doc_note("x.pdf"))

    def test_sin_nombre_no_rompe(self):
        self.assertIn("documento.pdf", uploaded_doc_note(""))
        self.assertIn("documento.pdf", uploaded_doc_note(None))


class UserMessageForLlmTest(unittest.TestCase):
    def test_sin_adjunto_el_mensaje_no_cambia(self):
        self.assertEqual(user_message_for_llm("hola", None, False), "hola")
        self.assertEqual(user_message_for_llm("hola", "x.pdf", False), "hola")

    def test_con_adjunto_se_aclara_en_el_propio_mensaje(self):
        msg = user_message_for_llm("corregí el texto", "registro.pdf", True)
        self.assertTrue(msg.startswith("corregí el texto"))  # el pedido original va primero e intacto
        self.assertIn("«registro.pdf»", msg)
        self.assertIn("No le pidas que pegue el texto", msg)

    def test_sin_nombre_no_rompe(self):
        self.assertIn("documento.pdf", user_message_for_llm("x", None, True))


if __name__ == "__main__":
    unittest.main()
