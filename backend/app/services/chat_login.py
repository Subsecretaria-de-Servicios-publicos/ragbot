"""
app/services/chat_login.py — Login de los usuarios del chat privado (bots con require_login).

Son cuentas propias de cada bot (ChatUser), separadas de los usuarios del dashboard. El token
que se emite es de tipo "chat" y lleva el bot al que pertenece: no sirve en el dashboard (que
exige tipo "access") ni en otro bot.
"""
import asyncio
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.models.models import ChatUser

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._@+-]{2,99}$")
MAX_PASSWORD_BYTES = 72  # límite de bcrypt: más allá de esto ignora el resto sin avisar
MIN_PASSWORD_CHARS = 8
# Sin 0/O/1/l/I: se le dicta o se le manda por mail al usuario y se confunden al tipearlas
_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"

# Hash de relleno: cuando el usuario no existe se verifica contra este igual, para que la
# respuesta tarde lo mismo y no se pueda averiguar qué usuarios existen midiendo tiempos.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def normalize_username(raw: str) -> str:
    username = (raw or "").strip().lower()
    if not USERNAME_RE.match(username):
        raise ValueError("El usuario debe tener entre 3 y 100 caracteres: letras, números y . _ @ + -")
    return username


def validate_password(password: str) -> str:
    if len(password or "") < MIN_PASSWORD_CHARS:
        raise ValueError(f"La contraseña debe tener al menos {MIN_PASSWORD_CHARS} caracteres")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise ValueError("La contraseña es demasiado larga")
    return password


def generate_password(length: int = 12) -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))


async def authenticate(db: AsyncSession, bot_id: str, username: str, password: str,
                       now: Optional[datetime] = None) -> Optional[ChatUser]:
    """El usuario si las credenciales son correctas; None en cualquier otro caso (no existe,
    inactivo, bloqueado o contraseña mal) — el llamador responde siempre lo mismo."""
    now = now or datetime.now(timezone.utc)
    try:
        uname = normalize_username(username)
    except ValueError:
        await asyncio.to_thread(verify_password, password or "", _DUMMY_HASH)
        return None
    user = await db.scalar(select(ChatUser).where(ChatUser.chatbot_id == bot_id, ChatUser.username == uname))
    if not user or not user.is_active or (user.locked_until and user.locked_until > now):
        await asyncio.to_thread(verify_password, password or "", _DUMMY_HASH)
        return None
    if not await asyncio.to_thread(verify_password, password or "", user.password_hash):
        user.failed_attempts = (user.failed_attempts or 0) + 1
        if user.failed_attempts >= settings.CHAT_LOGIN_MAX_FAILURES:
            user.locked_until = now + timedelta(minutes=settings.CHAT_LOGIN_LOCK_MINUTES)
            user.failed_attempts = 0
        await db.commit()
        return None
    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    await db.commit()
    return user


def create_chat_token(user_id: str, bot_id: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=settings.CHAT_LOGIN_TOKEN_HOURS)
    return jwt.encode({"sub": user_id, "bot": bot_id, "type": "chat", "exp": expire},
                      settings.SECRET_KEY, algorithm=settings.ALGORITHM)


async def user_from_token(db: AsyncSession, token: Optional[str], bot_id: str) -> Optional[ChatUser]:
    """El usuario dueño del token, si es de este bot y la cuenta sigue activa (se revalida contra
    la BD en cada pedido: desactivar a alguien corta su acceso enseguida, sin esperar al vencimiento)."""
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    if payload.get("type") != "chat" or payload.get("bot") != bot_id:
        return None
    user = await db.get(ChatUser, payload.get("sub"))
    if not user or not user.is_active or user.chatbot_id != bot_id:
        return None
    return user
