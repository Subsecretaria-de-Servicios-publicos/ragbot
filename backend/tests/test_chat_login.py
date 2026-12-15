"""Login del chat privado: validaciones, tokens (tipo y bot) y bloqueo de cuenta.

Correr desde backend/:  ./venv/bin/python -m unittest discover -s tests -v
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("DATABASE_URL_SYNC", "postgresql://u:p@localhost/db")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from fastapi import HTTPException  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.security import (  # noqa: E402
    _decode_access_token, create_access_token, hash_password,
)
from app.services import chat_login  # noqa: E402

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def make_user(**kw):
    base = dict(id="u1", chatbot_id="bot1", username="ana", is_active=True, failed_attempts=0,
                locked_until=None, last_login_at=None, password_hash=hash_password("clave-correcta"))
    return SimpleNamespace(**{**base, **kw})


class FakeDB:
    def __init__(self, user=None):
        self.user, self.commits = user, 0

    async def scalar(self, _query):
        return self.user

    async def get(self, _model, _id):
        return self.user

    async def commit(self):
        self.commits += 1


class ValidationTest(unittest.TestCase):
    def test_usuario_se_normaliza_a_minusculas(self):
        self.assertEqual(chat_login.normalize_username("  Ana.Perez "), "ana.perez")
        self.assertEqual(chat_login.normalize_username("ana@mail.gob.ar"), "ana@mail.gob.ar")

    def test_usuarios_invalidos(self):
        for raw in ("", "ab", "con espacio", "ñandú", "-empieza", "a" * 101, "x;drop", None):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                chat_login.normalize_username(raw)

    def test_contrasenas(self):
        self.assertEqual(chat_login.validate_password("12345678"), "12345678")
        for raw in ("", "corta", "x" * 73, "ñ" * 40):  # 40 ñ = 80 bytes: bcrypt las truncaría en 72
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                chat_login.validate_password(raw)

    def test_contrasena_generada_cumple_la_politica(self):
        pw = chat_login.generate_password()
        self.assertEqual(len(pw), 12)
        chat_login.validate_password(pw)
        self.assertNotEqual(pw, chat_login.generate_password())


class TokenTest(unittest.IsolatedAsyncioTestCase):
    async def test_token_valido_del_bot(self):
        user = make_user()
        got = await chat_login.user_from_token(FakeDB(user), chat_login.create_chat_token("u1", "bot1"), "bot1")
        self.assertIs(got, user)

    async def test_token_de_otro_bot_se_rechaza(self):
        token = chat_login.create_chat_token("u1", "bot1")
        self.assertIsNone(await chat_login.user_from_token(FakeDB(make_user()), token, "bot2"))

    async def test_usuario_inactivo_o_de_otro_bot_se_rechaza(self):
        token = chat_login.create_chat_token("u1", "bot1")
        self.assertIsNone(await chat_login.user_from_token(FakeDB(make_user(is_active=False)), token, "bot1"))
        self.assertIsNone(await chat_login.user_from_token(FakeDB(make_user(chatbot_id="otro")), token, "bot1"))
        self.assertIsNone(await chat_login.user_from_token(FakeDB(None), token, "bot1"))

    async def test_token_de_admin_no_sirve_en_el_chat(self):
        admin_token = create_access_token({"sub": "u1", "bot": "bot1"})
        self.assertIsNone(await chat_login.user_from_token(FakeDB(make_user()), admin_token, "bot1"))

    def test_token_del_chat_no_sirve_como_token_de_admin(self):
        with self.assertRaises(HTTPException) as ctx:
            _decode_access_token(chat_login.create_chat_token("u1", "bot1"))
        self.assertEqual(ctx.exception.status_code, 401)

    async def test_basura_o_vacio(self):
        for raw in (None, "", "no.es.un.token"):
            self.assertIsNone(await chat_login.user_from_token(FakeDB(make_user()), raw, "bot1"))


class AuthenticateTest(unittest.IsolatedAsyncioTestCase):
    async def test_ok_limpia_los_fallos_y_registra_el_ingreso(self):
        user = make_user(failed_attempts=3)
        got = await chat_login.authenticate(FakeDB(user), "bot1", "ANA", "clave-correcta", NOW)
        self.assertIs(got, user)
        self.assertEqual((user.failed_attempts, user.last_login_at), (0, NOW))

    async def test_clave_mala_suma_fallos_y_al_limite_bloquea(self):
        user = make_user()
        for _ in range(settings.CHAT_LOGIN_MAX_FAILURES):
            self.assertIsNone(await chat_login.authenticate(FakeDB(user), "bot1", "ana", "mala", NOW))
        self.assertEqual(user.locked_until, NOW + timedelta(minutes=settings.CHAT_LOGIN_LOCK_MINUTES))

    async def test_cuenta_bloqueada_rechaza_hasta_con_la_clave_correcta_y_luego_vuelve(self):
        user = make_user(locked_until=NOW + timedelta(minutes=5))
        self.assertIsNone(await chat_login.authenticate(FakeDB(user), "bot1", "ana", "clave-correcta", NOW))
        later = NOW + timedelta(minutes=6)
        self.assertIs(await chat_login.authenticate(FakeDB(user), "bot1", "ana", "clave-correcta", later), user)

    async def test_inexistente_inactivo_o_usuario_invalido(self):
        self.assertIsNone(await chat_login.authenticate(FakeDB(None), "bot1", "nadie", "x", NOW))
        self.assertIsNone(await chat_login.authenticate(FakeDB(make_user(is_active=False)), "bot1", "ana", "clave-correcta", NOW))
        self.assertIsNone(await chat_login.authenticate(FakeDB(make_user()), "bot1", "con espacio", "clave-correcta", NOW))


if __name__ == "__main__":
    unittest.main()
