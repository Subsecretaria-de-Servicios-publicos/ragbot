"""Qué bots ve cada rol: solo superadmin ve todos; el resto, los propios o asignados.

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

from fastapi import HTTPException  # noqa: E402

from app.api import routers  # noqa: E402


class FakeDB:
    async def get(self, model, key):
        return SimpleNamespace(id=key, owner_id="dueño")


class BotAccessTest(unittest.IsolatedAsyncioTestCase):
    async def access(self, role, sub="otro", assigned=False):
        with mock.patch.object(routers, "_is_assigned", mock.AsyncMock(return_value=assigned)):
            return await routers._get_owned_chatbot("b1", {"role": role, "sub": sub}, FakeDB())

    async def test_superadmin_ve_cualquier_bot(self):
        self.assertEqual((await self.access("superadmin")).id, "b1")
        self.assertIsNone(routers._visible_bot_ids({"role": "superadmin", "sub": "x"}))

    async def test_resto_de_los_roles_sin_acceso_recibe_404(self):
        for role in ("admin", "operator", "viewer"):
            with self.subTest(role=role):
                with self.assertRaises(HTTPException) as ctx:
                    await self.access(role)
                self.assertEqual(ctx.exception.status_code, 404)
                self.assertIsNotNone(routers._visible_bot_ids({"role": role, "sub": "x"}))

    async def test_dueño_o_asignado_accede(self):
        for role in ("admin", "operator", "viewer"):
            with self.subTest(role=role):
                self.assertEqual((await self.access(role, sub="dueño")).id, "b1")
                self.assertEqual((await self.access(role, assigned=True)).id, "b1")


if __name__ == "__main__":
    unittest.main()
