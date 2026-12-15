"""Exportación a Excel: el texto del visitante nunca se guarda como fórmula.

Correr desde backend/:  ./venv/bin/python -m unittest discover -s tests -v
"""
import io
import os
import sys
import unittest
from datetime import datetime, timezone

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("DATABASE_URL_SYNC", "postgresql://u:p@localhost/db")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from openpyxl import load_workbook  # noqa: E402

from app.services.conversation_export import build_xlsx  # noqa: E402

WHEN = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


def conv(**kw):
    return {"bot": "Bot", "id": "c1", "session_id": "s1", "chat_user": "ana", "ip": "200.45.1.2", "started_at": WHEN,
            "last_activity": WHEN, "total_messages": 2, "total_tokens": 10, "chat": "", **kw}


def msg(content, **kw):
    return {"bot": "Bot", "conversation_id": "c1", "created_at": WHEN, "role": "user", "content": content,
            "chat_user": "ana", "ip": "200.45.1.2", "model_used": None, "total_tokens": 0, "cost_usd": None, "latency_ms": None, **kw}


class ExportTest(unittest.TestCase):
    def load(self, convs, msgs):
        return load_workbook(io.BytesIO(build_xlsx(convs, msgs)))

    def test_hojas_y_encabezados(self):
        wb = self.load([conv()], [msg("hola")])
        self.assertEqual(wb.sheetnames, ["Conversaciones", "Mensajes"])
        self.assertEqual(wb["Conversaciones"]["B1"].value, "ID conversación")
        self.assertEqual(wb["Mensajes"]["D2"].value, "Usuario")
        self.assertEqual(wb["Conversaciones"]["D2"].value, "ana")
        self.assertEqual(wb["Conversaciones"]["E2"].value, "200.45.1.2")
        self.assertEqual(wb["Mensajes"]["F2"].value, "ana")
        self.assertEqual(wb["Mensajes"]["G2"].value, "200.45.1.2")

    def test_fecha_en_hora_argentina(self):
        wb = self.load([conv()], [])
        self.assertEqual(wb["Conversaciones"]["F2"].value, datetime(2026, 12, 10, 12, 0))

    def test_texto_con_formula_queda_como_texto(self):
        for malicioso in ('=HYPERLINK("http://x","clic")', "=1+1", "+cmd|' /C calc'!A0", "@SUM(1)"):
            with self.subTest(malicioso=malicioso):
                wb = self.load([conv(session_id=malicioso, chat=malicioso)], [msg(malicioso)])
                for cell in (wb["Conversaciones"]["C2"], wb["Conversaciones"]["J2"], wb["Mensajes"]["E2"]):
                    self.assertEqual(cell.data_type, "s")
                    self.assertEqual(cell.value, malicioso)

    def test_caracteres_ilegales_y_texto_largo_no_rompen_el_archivo(self):
        wb = self.load([conv()], [msg("a\x00b\x07c"), msg("x" * 40000)])
        self.assertEqual(wb["Mensajes"]["E2"].value, "abc")
        self.assertEqual(len(wb["Mensajes"]["E3"].value), 32000)


    def test_chat_completo_en_una_celda_con_saltos_de_linea(self):
        from app.services.conversation_export import transcript
        texto = transcript([msg("hola"), msg("buen día", role="assistant")])
        self.assertEqual(texto, "Usuario: hola\n\nBot: buen día")
        wb = self.load([conv(chat=texto)], [])
        self.assertEqual(wb["Conversaciones"]["J2"].value, texto)
        self.assertTrue(wb["Conversaciones"]["J2"].alignment.wrap_text)

    def test_chat_larguisimo_se_recorta_con_aviso(self):
        from app.services.conversation_export import transcript
        texto = transcript([msg("x" * 40000)])
        self.assertLessEqual(len(texto), 32000)
        self.assertIn("hoja Mensajes", texto)


if __name__ == "__main__":
    unittest.main()
