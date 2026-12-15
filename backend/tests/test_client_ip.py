"""IP del cliente detrás de un proxy: se descartan los valores que no son una dirección.

Correr desde backend/:  ./venv/bin/python -m unittest discover -s tests -v
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("DATABASE_URL_SYNC", "postgresql://u:p@localhost/db")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core import net  # noqa: E402


def req(xff=None, real=None, peer="127.0.0.1"):
    headers = {k: v for k, v in (("x-forwarded-for", xff), ("x-real-ip", real)) if v is not None}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer))


class ClientIpTest(unittest.TestCase):
    def ip(self, request, trust=True):
        with mock.patch.object(net.settings, "TRUST_PROXY_HEADERS", trust):
            return net.get_client_ip(request)

    def test_valid_ip(self):
        for raw, esperado in (("200.45.1.2", "200.45.1.2"), (" 200.45.1.2:5555 ", "200.45.1.2"),
                              ("[2800::1]:443", "2800::1"), ("2800::1", "2800::1"),
                              ("(null)", None), ("unknown", None), ("", None), (None, None), ("999.1.1.1", None)):
            with self.subTest(raw=raw):
                self.assertEqual(net.valid_ip(raw), esperado)

    def test_forwarded_normal(self):
        self.assertEqual(self.ip(req(xff="200.45.1.2, 10.0.0.5")), "200.45.1.2")

    def test_null_se_descarta_y_se_usa_la_siguiente_valida(self):
        self.assertEqual(self.ip(req(xff="(null), 10.0.0.5")), "10.0.0.5")

    def test_solo_null_cae_a_x_real_ip_y_luego_a_la_conexion(self):
        self.assertEqual(self.ip(req(xff="(null)", real="200.45.1.2")), "200.45.1.2")
        self.assertEqual(self.ip(req(xff="(null)", peer="10.9.9.9")), "10.9.9.9")

    def test_sin_confianza_en_el_proxy_se_ignoran_los_headers(self):
        self.assertEqual(self.ip(req(xff="1.2.3.4", peer="10.9.9.9"), trust=False), "10.9.9.9")


if __name__ == "__main__":
    unittest.main()
