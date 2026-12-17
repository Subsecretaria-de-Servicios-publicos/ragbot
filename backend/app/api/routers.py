"""
app/api/routers.py — Todos los endpoints FastAPI
"""
import os
import shutil
import tempfile
import re
import json
import html
import uuid
import asyncio
import secrets
import hashlib
import aiofiles
from datetime import datetime, timezone
from typing import Optional, List
from fastapi import Query, APIRouter, Depends, Header, HTTPException, UploadFile, File, Form, status, BackgroundTasks, Request
from starlette.datastructures import UploadFile as StarletteUploadFile
from fastapi.responses import JSONResponse, HTMLResponse, FileResponse, Response
from sqlalchemy import select, func, update, delete, text, or_, case
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, EmailStr, field_validator, model_validator
import structlog

from app.db.session import get_db
from app.services.alert_service import notify_bot_failure, notify_bot_event, send_human_contact_email
from app.models.models import (
    User, Chatbot, Document, DocumentChunk, Conversation, Message,
    UserRole, DocumentStatus, APIKey, AIProviderConfig, ChatbotAssignment, ChatUser,
    HumanContactRequest, ContactRequestStatus, BotFile, MessageRole,
    BotForm, BotFormField, BotFormSubmission, BotFormSubmissionFile, FormFieldType,
    KnowledgeTable, KnowledgeField, KnowledgeRow, KnowledgeFieldType,
)
from app.core.security import (
    hash_password, verify_password,
    create_access_token, create_refresh_token, decode_token,
    get_current_user_payload, require_role,
)
from app.core.config import settings
from app.core.net import get_client_ip, valid_ip
from app.services import chat_login, site_guide
from app.core.crypto import encrypt_secret, decrypt_secret, scrub_secrets
from app.services.bot_keys import BotUnavailable, MSG_UNAVAILABLE, month_usage, current_month, record_usage
from app.services.chat_service import ChatService
from app.services.rag_service import RAGService, DocumentExtractor
from app.services.sovra_client import SovraClient, SovraError
from app.services.sovra_login import SovraLoginService, normalize_dni
from app.services.sovra_login_store import SqlLoginStore
import segno

logger = structlog.get_logger()

# Ruta al chat.html (relativa a donde corre uvicorn, o absoluta)
CHAT_HTML_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "..", "frontend", "widget", "chat.html")


# ═══════════════════════════════════════════════════════════════
# SCHEMAS
# ═══════════════════════════════════════════════════════════════

class LoginRequest(BaseModel):
    username: str
    password: str

class RefreshRequest(BaseModel):
    refresh_token: str

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    role: str
    user_id: str

class ChatRequest(BaseModel):
    message: str
    session_id: str
    user_identifier: Optional[str] = None
    page_path: Optional[str] = None  # ruta de la página del sitio donde está el widget (guía del sitio)


class ContactRequestCreate(BaseModel):
    """Formulario 'hablar con una persona' que completa el usuario final en el chat."""
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    question: str
    session_id: Optional[str] = None  # para linkear con la conversación, si existe

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("El nombre es obligatorio")
        if len(v) > 200:
            raise ValueError("El nombre es demasiado largo")
        return v

    @field_validator("question")
    @classmethod
    def _check_question(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("Contanos tu consulta")
        if len(v) > 2000:
            raise ValueError("La consulta es demasiado larga (máx 2000 caracteres)")
        return v

    @field_validator("email")
    @classmethod
    def _check_email(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            return None
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Email inválido")
        return v

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, v):
        if v is None:
            return v
        digits = "".join(c for c in v if c.isdigit())
        if not digits:
            return None
        if not (8 <= len(digits) <= 15):
            raise ValueError("Teléfono inválido (incluí código de país, ej: 5493871234567)")
        return digits

    @model_validator(mode="after")
    def _check_has_contact(self):
        if not self.email and not self.phone:
            raise ValueError("Dejanos un email o un teléfono para poder responderte")
        return self


class ChatbotCreate(BaseModel):
    name: str
    description: Optional[str] = None
    ai_provider: str = "google"
    ai_model: str = "gemini-2.5-flash-lite"
    temperature: float = 0.7
    max_tokens: int = 1000
    system_prompt: Optional[str] = None
    welcome_message: str = "¡Hola! ¿En qué puedo ayudarte?"
    bot_name: str = "Asistente"
    bot_avatar_url: Optional[str] = None
    widget_config: Optional[dict] = None
    top_k: int = 5
    similarity_threshold: float = 0.7
    is_public: bool = False
    suggested_questions: Optional[list[str]] = None  # hasta 4, se muestran como botones de ejemplo al inicio del chat
    contact_email: Optional[str] = None  # contacto para intervención humana
    contact_whatsapp: Optional[str] = None  # ídem, con código de país (se guardan solo dígitos)
    allow_user_uploads: Optional[bool] = None  # permite subir un PDF en el chat para analizarlo (solo admin/owner)
    allow_web_search: Optional[bool] = None  # tool de búsqueda en internet del proveedor (no todos lo soportan igual)
    web_search_max_uses: Optional[int] = None  # tope de búsquedas por respuesta; solo Anthropic lo hace cumplir

    @field_validator("web_search_max_uses")
    @classmethod
    def _check_web_search_max_uses(cls, v):
        # 0 = "sin tope explícito" (usa el default del proveedor): se guarda tal cual, igual que
        # monthly_token_limit — si lo convirtiéramos a None acá, el PATCH lo descartaría
        # (exclude_none) y nunca se podría volver a poner en blanco un valor ya guardado.
        if v is None or v == 0:
            return v
        if v < 1 or v > 20:
            raise ValueError("El tope de búsquedas tiene que estar entre 1 y 20")
        return v

    @field_validator("suggested_questions")
    @classmethod
    def _check_suggested_questions(cls, v):
        if v is None:
            return v
        v = [q.strip() for q in v if q and q.strip()]
        if len(v) > 4:
            raise ValueError(f"Máximo 4 preguntas de ejemplo")
        if any(len(q) > 300 for q in v):
            raise ValueError(f"Cada pregunta de ejemplo puede tener hasta 300 caracteres")
        return v  # [] explícito borra (no None: exclude_none del PATCH lo descartaría)

    @field_validator("contact_email")
    @classmethod
    def _check_contact_email(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            return ""  # "" explícito borra (no None: exclude_none del PATCH lo descartaría)
        import re as _re
        if not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Email de contacto inválido")
        return v

    @field_validator("contact_whatsapp")
    @classmethod
    def _check_contact_whatsapp(cls, v):
        if v is None:
            return v
        digits = "".join(c for c in v if c.isdigit())
        if not digits:
            return ""  # "" explícito borra (no None: exclude_none del PATCH lo descartaría)
        if not (8 <= len(digits) <= 15):
            raise ValueError("Número de WhatsApp inválido (incluí código de país, ej: 5493871234567)")
        return digits

class ChatbotUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    ai_provider: Optional[str] = None
    ai_model: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    system_prompt: Optional[str] = None
    welcome_message: Optional[str] = None
    bot_name: Optional[str] = None
    widget_config: Optional[dict] = None
    top_k: Optional[int] = None
    similarity_threshold: Optional[float] = None
    is_active: Optional[bool] = None
    is_public: Optional[bool] = None
    require_login: Optional[bool] = None  # chat privado: solo admin
    monthly_token_limit: Optional[int] = None  # solo admin; 0 = sin límite
    suggested_questions: Optional[list[str]] = None  # hasta 4, [] o null = sin ejemplos
    contact_email: Optional[str] = None
    contact_whatsapp: Optional[str] = None
    allow_user_uploads: Optional[bool] = None
    allow_web_search: Optional[bool] = None
    web_search_max_uses: Optional[int] = None

    @field_validator("web_search_max_uses")
    @classmethod
    def _check_web_search_max_uses(cls, v):
        # 0 = "sin tope explícito" (usa el default del proveedor): se guarda tal cual, igual que
        # monthly_token_limit — si lo convirtiéramos a None acá, el PATCH lo descartaría
        # (exclude_none) y nunca se podría volver a poner en blanco un valor ya guardado.
        if v is None or v == 0:
            return v
        if v < 1 or v > 20:
            raise ValueError("El tope de búsquedas tiene que estar entre 1 y 20")
        return v

    @field_validator("suggested_questions")
    @classmethod
    def _check_suggested_questions(cls, v):
        if v is None:
            return v
        v = [q.strip() for q in v if q and q.strip()]
        if len(v) > 4:
            raise ValueError(f"Máximo 4 preguntas de ejemplo")
        if any(len(q) > 300 for q in v):
            raise ValueError(f"Cada pregunta de ejemplo puede tener hasta 300 caracteres")
        return v  # [] explícito borra (no None: exclude_none del PATCH lo descartaría)

    @field_validator("contact_email")
    @classmethod
    def _check_contact_email(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            return ""  # "" explícito borra (no None: exclude_none del PATCH lo descartaría)
        import re as _re
        if not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Email de contacto inválido")
        return v

    @field_validator("contact_whatsapp")
    @classmethod
    def _check_contact_whatsapp(cls, v):
        if v is None:
            return v
        digits = "".join(c for c in v if c.isdigit())
        if not digits:
            return ""  # "" explícito borra (no None: exclude_none del PATCH lo descartaría)
        if not (8 <= len(digits) <= 15):
            raise ValueError("Número de WhatsApp inválido (incluí código de país, ej: 5493871234567)")
        return digits

class UserCreate(BaseModel):
    email: EmailStr
    username: str
    password: str
    full_name: Optional[str] = None
    role: UserRole = UserRole.viewer

class APIKeyCreate(BaseModel):
    name: str = "Default"
    allowed_origins: Optional[List[str]] = None

class APIKeyUpdate(BaseModel):
    name: Optional[str] = None
    allowed_origins: Optional[List[str]] = None
    is_active: Optional[bool] = None


def _hash_api_key(raw_key: str) -> str:
    # Las API keys ya son secretos de alta entropía generados por el server:
    # alcanza un hash rápido (a diferencia de las contraseñas, que usan bcrypt).
    return hashlib.sha256(raw_key.encode()).hexdigest()


# ═══════════════════════════════════════════════════════════════
# AUTH
# ═══════════════════════════════════════════════════════════════

auth_router = APIRouter(prefix="/auth", tags=["auth"])


async def _login_success(db: AsyncSession, user: User) -> TokenResponse:
    """Emite los JWT y registra el último login. Lo comparten todos los métodos de login."""
    payload = {"sub": user.id, "username": user.username, "role": user.role.value}
    await db.execute(update(User).where(User.id == user.id).values(last_login=datetime.now(timezone.utc)))
    await db.commit()
    return TokenResponse(
        access_token=create_access_token(payload),
        refresh_token=create_refresh_token(payload),
        role=user.role.value,
        user_id=user.id,
    )


@auth_router.post("/login", response_model=TokenResponse)
async def login(data: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.username == data.username))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciales inválidas")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Usuario desactivado")
    return await _login_success(db, user)


# ─── Login con Sovra ID ──────────────────────────────────────
# El usuario presenta una credencial verificable desde su wallet; se lo busca por DNI
# (users.sovra_identifier). Lógica en services/sovra_login.py. Apagado por defecto.

def _sovra_login_configured() -> bool:
    return bool(settings.SOVRA_BASE_URL and settings.SOVRA_API_KEY)


@auth_router.get("/methods")
async def login_methods():
    """Qué métodos de login ofrece la pantalla de ingreso (para mostrar u ocultar el botón de Sovra)."""
    return {"password": True, "sovra": settings.SOVRA_LOGIN_ENABLED and _sovra_login_configured()}


def _sovra_login_service(db: AsyncSession) -> SovraLoginService:
    if not settings.SOVRA_LOGIN_ENABLED:
        raise HTTPException(404, "Not Found")
    if not _sovra_login_configured():
        logger.error("sovra_login_misconfigured")
        raise HTTPException(503, "El login con Sovra ID no está disponible")
    try:
        client = SovraClient()
    except SovraError as e:
        logger.error("sovra_login_misconfigured", error=str(e))
        raise HTTPException(503, "El login con Sovra ID no está disponible")
    return SovraLoginService(SqlLoginStore(db), client)


async def _sovra_start_rate_limit(request: Request) -> None:
    """Cada intento crea una sesión en Sovra, así que lleva un tope propio, más bajo que el
    rate limit general. Mismo criterio que el middleware: si Redis no está, no se bloquea."""
    try:
        import redis.asyncio as redis_async
        r = redis_async.from_url(settings.REDIS_URL, decode_responses=True)
        key = f"rl:sovra_start:{get_client_ip(request)}"
        current = await r.incr(key)
        if current == 1:
            await r.expire(key, settings.SOVRA_START_RATE_WINDOW_SECONDS)
        await r.aclose()
    except Exception:
        return
    if current > settings.SOVRA_START_RATE_LIMIT:
        raise HTTPException(429, "Demasiados intentos. Probá de nuevo en un momento.",
                            headers={"Retry-After": str(settings.SOVRA_START_RATE_WINDOW_SECONDS)})


async def _sovra_start(request: Request, db: AsyncSession, purpose: str = "login", user_id: Optional[str] = None) -> dict:
    svc = _sovra_login_service(db)
    await _sovra_start_rate_limit(request)
    try:
        res = await svc.start(get_client_ip(request), request.headers.get("user-agent"), purpose, user_id)
    except SovraError as e:
        logger.error("sovra_login_start_failed", purpose=purpose, error=scrub_secrets(str(e)))
        raise HTTPException(503, "No se pudo iniciar el ingreso con Sovra ID")
    return {
        "login_id": res.login_id,
        "poll_secret": res.poll_secret,  # solo se entrega ahora; el navegador lo manda en X-Poll-Secret
        "authorization_request_uri": res.uri,  # lo que va en el QR / link a la wallet
        # QR listo para un <img src>. Fondo blanco fijo: el dashboard es oscuro y un QR sobre fondo
        # oscuro no lo leen todas las cámaras. Se dibuja acá para no sumar una librería al navegador.
        "qr_data_uri": segno.make(res.uri, error="l").svg_data_uri(scale=5, border=2, dark="#000", light="#fff"),
        "expires_at": res.expires_at.isoformat(),
        "ttl_seconds": int((res.expires_at - datetime.now(timezone.utc)).total_seconds()),
    }


@auth_router.post("/sovra/start", status_code=201)
async def sovra_login_start(request: Request, db: AsyncSession = Depends(get_db)):
    return await _sovra_start(request, db)


# Vincular: un usuario YA logueado asocia el DNI de su credencial a su cuenta (en vez de que un
# superadmin lo tipee) y fija la wallet (holder_did) que después puede entrar por Sovra ID. El
# usuario sale del token, nunca del navegador. Solo si todavía no tiene wallet vinculada y su DNI
# está sin cargar o es el de la credencial: cambiarla lo hace un admin (con un token robado se
# podría, si no, vincular una wallet ajena y quedar con una puerta de entrada permanente).
@auth_router.post("/sovra/link/start", status_code=201)
async def sovra_link_start(request: Request, payload: dict = Depends(get_current_user_payload),
                           db: AsyncSession = Depends(get_db)):
    return await _sovra_start(request, db, purpose="link", user_id=payload["sub"])


@auth_router.get("/sovra/link/{login_id}")
async def sovra_link_status(login_id: str, x_poll_secret: Optional[str] = Header(None),
                            payload: dict = Depends(get_current_user_payload),
                            db: AsyncSession = Depends(get_db)):
    svc = _sovra_login_service(db)
    res = await svc.poll(login_id, x_poll_secret or "", purpose="link", user_id=payload["sub"])
    if res is None:
        raise HTTPException(404, "Intento de vinculación inexistente")
    out = {"status": res.status}
    if res.reason:
        out["reason"] = res.reason  # 'taken' | 'already_linked' | 'mismatch'
    return out


@auth_router.get("/sovra/{login_id}")
async def sovra_login_status(login_id: str, x_poll_secret: Optional[str] = Header(None),
                             db: AsyncSession = Depends(get_db)):
    # El secreto va en un header (no en la URL) para que no quede en logs ni en el historial.
    svc = _sovra_login_service(db)
    res = await svc.poll(login_id, x_poll_secret or "", purpose="login")
    if res is None:  # no existe, secreto incorrecto o es un intento de vinculación: misma respuesta
        raise HTTPException(404, "Intento de login inexistente")
    if res.status != "ok":
        return {"status": res.status}
    user = await db.get(User, res.user_id)
    if not user or not user.is_active:  # pudo desactivarse entre la verificación y la entrega
        return {"status": "failed"}
    tokens = await _login_success(db, user)
    return {"status": "ok", **tokens.model_dump()}


@auth_router.post("/refresh")
async def refresh_token(data: RefreshRequest, db: AsyncSession = Depends(get_db)):
    # El token va en el body (no en query string) para que no termine en logs/historial del navegador.
    payload = decode_token(data.refresh_token)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Token inválido")
    user = await db.get(User, payload.get("sub"))
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Usuario inactivo o inexistente")
    new_payload = {"sub": user.id, "username": user.username, "role": user.role.value}
    return {"access_token": create_access_token(new_payload), "token_type": "bearer"}


@auth_router.get("/me")
async def me(payload: dict = Depends(get_current_user_payload), db: AsyncSession = Depends(get_db)):
    user = await db.get(User, payload["sub"])
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return {"id": user.id, "email": user.email, "username": user.username,
            "role": user.role.value, "full_name": user.full_name,
            "sovra_linked": bool(user.sovra_holder_did)}


# ═══════════════════════════════════════════════════════════════
# USERS
# ═══════════════════════════════════════════════════════════════

users_router = APIRouter(prefix="/users", tags=["users"])


@users_router.get("/")
async def list_users(payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).order_by(User.created_at.desc()))
    users = result.scalars().all()
    # full_name lo necesita el modal de edición (antes no venía y al guardar se pisaba con vacío).
    # El DNI completo solo lo ve el superadmin, que es quien lo puede editar; el resto ve si hay uno.
    is_super = payload["role"] == "superadmin"
    return [{"id": u.id, "email": u.email, "username": u.username, "full_name": u.full_name,
             "role": u.role.value, "is_active": u.is_active,
             "has_sovra_id": bool(u.sovra_holder_did),  # wallet vinculada = puede entrar por Sovra ID
             **({"sovra_identifier": u.sovra_identifier} if is_super else {})} for u in users]


@users_router.post("/", status_code=201)
async def create_user(data: UserCreate, payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == data.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Email ya registrado")
    user = User(email=data.email, username=data.username,
                hashed_password=hash_password(data.password),
                full_name=data.full_name, role=data.role)
    db.add(user)
    await db.commit()
    return {"id": user.id, "email": user.email, "role": user.role.value}


@users_router.patch("/{user_id}")
async def update_user(user_id: str, data: dict, payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if "sovra_identifier" in data:
        raw = data["sovra_identifier"]
        ident = normalize_dni(raw) if raw not in (None, "") else None
        if raw not in (None, "") and ident is None:
            raise HTTPException(status_code=422, detail="DNI inválido")
        if ident:
            dup = await db.execute(select(User.id).where(User.sovra_identifier == ident, User.id != user_id))
            if dup.first():
                raise HTTPException(status_code=409, detail="Ese DNI ya está asignado a otro usuario")
        if ident != user.sovra_identifier:
            # Otro DNI = otra persona: la wallet vinculada deja de valer y hay que volver a vincular
            user.sovra_holder_did = None
        data = {**data, "sovra_identifier": ident}
    for k, v in data.items():
        if hasattr(user, k) and k not in ("id", "hashed_password", "sovra_holder_did"):
            setattr(user, k, v)
    if "password" in data:
        user.hashed_password = hash_password(data["password"])
    await db.commit()
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# CHATBOTS
# ═══════════════════════════════════════════════════════════════

chatbots_router = APIRouter(prefix="/chatbots", tags=["chatbots"])


def _make_slug(name: str) -> str:
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    return f"{slug}-{str(uuid.uuid4())[:8]}"


# Campos que un usuario asignado (no dueño, no admin/superadmin) puede editar de un bot.
# (Qué bots puede tocar cada uno lo decide _get_owned_chatbot; esto es qué le permite su rol.)
# El resto (proveedor/modelo de IA, temperatura, is_public, is_active, etc.) queda reservado
# a admin/superadmin — separa "qué bot puede tocar" (asignación) de "qué le permite su rol".
ASSIGNEE_EDITABLE_FIELDS = {"description", "system_prompt", "welcome_message", "bot_name", "widget_config", "suggested_questions", "contact_email", "contact_whatsapp"}


async def _is_assigned(bot_id: str, user_id: str, db: AsyncSession) -> bool:
    result = await db.execute(
        select(ChatbotAssignment.id)
        .where(ChatbotAssignment.chatbot_id == bot_id, ChatbotAssignment.user_id == user_id)
    )
    return result.scalar_one_or_none() is not None


async def _get_owned_chatbot(bot_id: str, payload: dict, db: AsyncSession) -> Chatbot:
    """Devuelve el chatbot si el usuario es superadmin, su dueño, o tiene una asignación
    puntual sobre ese bot; 404 en caso contrario (para no revelar bots de otros usuarios)."""
    bot = await db.get(Chatbot, bot_id)
    if not bot:
        raise HTTPException(404, "Chatbot no encontrado")
    if payload["role"] == "superadmin" or bot.owner_id == payload["sub"]:
        return bot
    if await _is_assigned(bot_id, payload["sub"], db):
        return bot
    raise HTTPException(404, "Chatbot no encontrado")


def _visible_bot_ids(payload: dict):
    """Subquery con los ids de los bots que el usuario puede ver (dueño o asignado);
    None si ve todos (superadmin). Misma regla que _get_owned_chatbot."""
    if payload["role"] == "superadmin":
        return None
    assigned_ids = select(ChatbotAssignment.chatbot_id).where(ChatbotAssignment.user_id == payload["sub"])
    return select(Chatbot.id).where(or_(Chatbot.owner_id == payload["sub"], Chatbot.id.in_(assigned_ids)))


@chatbots_router.get("/")
async def list_chatbots(payload: dict = Depends(get_current_user_payload), db: AsyncSession = Depends(get_db)):
    query = select(Chatbot)
    visible = _visible_bot_ids(payload)
    if visible is not None:
        query = query.where(Chatbot.id.in_(visible))
    result = await db.execute(query.order_by(Chatbot.created_at.desc()))
    bots = result.scalars().all()
    return [{"id": b.id, "name": b.name, "slug": b.slug, "is_active": b.is_active,
             "ai_provider": b.ai_provider.value, "ai_model": b.ai_model,
             "total_conversations": b.total_conversations,
             "total_messages": b.total_messages,
             "total_tokens_used": b.total_tokens_used,
             "total_cost_usd": float(b.total_cost_usd or 0),
             "has_ai_key": bool(b.ai_api_key_encrypted) or b.ai_provider.value == "ollama"} for b in bots]


@chatbots_router.post("/", status_code=201)
async def create_chatbot(data: ChatbotCreate, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    bot = Chatbot(**data.model_dump(), slug=_make_slug(data.name), owner_id=payload["sub"])
    db.add(bot)
    await db.commit()
    return {"id": bot.id, "slug": bot.slug, "name": bot.name}


@chatbots_router.get("/{bot_id}")
async def get_chatbot(bot_id: str, payload: dict = Depends(get_current_user_payload), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    return {
        "id": bot.id, "name": bot.name, "slug": bot.slug,
        "description": bot.description, "is_active": bot.is_active,
        "is_public": bot.is_public, "require_login": bool(bot.require_login), "owner_id": bot.owner_id,
        "ai_provider": bot.ai_provider.value, "ai_model": bot.ai_model,
        "temperature": bot.temperature, "max_tokens": bot.max_tokens,
        "system_prompt": bot.system_prompt, "welcome_message": bot.welcome_message,
        "bot_name": bot.bot_name, "bot_avatar_url": bot.bot_avatar_url, "org_logo_url": bot.org_logo_url,
        "widget_config": bot.widget_config, "top_k": bot.top_k,
        "similarity_threshold": bot.similarity_threshold,
        "suggested_questions": bot.suggested_questions or [],
        "contact_email": bot.contact_email or "",
        "contact_whatsapp": bot.contact_whatsapp or "",
        "allow_user_uploads": bot.allow_user_uploads,
        "allow_web_search": bot.allow_web_search,
        "web_search_max_uses": bot.web_search_max_uses,
        "total_conversations": bot.total_conversations,
        "total_messages": bot.total_messages,
        "total_tokens_used": bot.total_tokens_used,
        "total_prompt_tokens": bot.total_prompt_tokens or 0,
        "total_completion_tokens": bot.total_completion_tokens or 0,
        "total_embedding_tokens": bot.total_embedding_tokens or 0,
        "total_web_searches": bot.total_web_searches or 0,
        "total_cost_usd": float(bot.total_cost_usd or 0),
        "usage_month_cost_usd": float(bot.usage_month_cost_usd or 0) if bot.usage_month == current_month() else 0.0,
        "created_at": bot.created_at.isoformat(),
        # API key propia: solo su estado. El valor no sale nunca; el detalle (últimos 4, quién/cuándo) solo para admin.
        "has_ai_key": bool(bot.ai_api_key_encrypted),
        **({"ai_key_hint": bot.ai_api_key_hint,
            "ai_key_updated_at": bot.ai_api_key_updated_at.isoformat() if bot.ai_api_key_updated_at else None}
           if payload["role"] in ("superadmin", "admin") else {}),
        "monthly_token_limit": bot.monthly_token_limit,
        "usage_month": current_month(),
        "usage_month_tokens": month_usage(bot),
    }


@chatbots_router.patch("/{bot_id}")
async def update_chatbot(bot_id: str, data: ChatbotUpdate, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    updates = data.model_dump(exclude_none=True)
    is_admin_or_owner = payload["role"] in ("superadmin", "admin") or bot.owner_id == payload["sub"]
    if not is_admin_or_owner:
        disallowed = set(updates) - ASSIGNEE_EDITABLE_FIELDS
        if disallowed:
            raise HTTPException(403, f"No tenés permiso para editar: {', '.join(sorted(disallowed))}")
    if isinstance(updates.get("widget_config"), dict) and "site_guide" in updates["widget_config"]:
        try:
            updates["widget_config"] = {**updates["widget_config"],
                                        "site_guide": site_guide.normalize_guide(updates["widget_config"]["site_guide"])}
        except ValueError as e:
            raise HTTPException(400, str(e))
    if "require_login" in updates and payload["role"] not in ("superadmin", "admin"):
        # Decide quién puede hablar con el bot: igual que el límite de gasto, no lo toca un operator (ni siendo dueño)
        raise HTTPException(403, "Solo un administrador puede activar o desactivar el login del chat")
    if "monthly_token_limit" in updates:
        # Control de gasto: solo admin/superadmin (aunque el operator sea dueño del bot)
        if payload["role"] not in ("superadmin", "admin"):
            raise HTTPException(403, "Solo un administrador puede cambiar el límite mensual de tokens")
        if updates["monthly_token_limit"] < 0:
            raise HTTPException(400, "El límite mensual no puede ser negativo")
        updates["monthly_token_limit"] = updates["monthly_token_limit"] or None  # 0 = sin límite
    if "ai_provider" in updates and updates["ai_provider"] != bot.ai_provider.value and bot.ai_api_key_encrypted:
        # La key pertenece al proveedor anterior: se descarta (hay que cargar la del nuevo)
        bot.ai_api_key_encrypted = bot.ai_api_key_hint = None
        bot.ai_api_key_updated_at, bot.ai_api_key_updated_by = datetime.now(timezone.utc), payload["sub"]
        logger.info("bot_api_key_cleared_provider_change", bot_id=bot.id, by=payload["sub"])
    for k, v in updates.items():
        setattr(bot, k, v)
    await db.commit()
    return {"ok": True}


class BotApiKeyUpdate(BaseModel):
    # Sin constraints de pydantic a propósito: un error de validación (422) devuelve el valor recibido
    # y no queremos que una key vuelva en una respuesta. Se valida a mano, sin repetirla.
    api_key: str


@chatbots_router.put("/{bot_id}/ai-key")
async def set_bot_api_key(bot_id: str, data: BotApiKeyUpdate, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    """Guarda (cifrada) la API key propia del bot. Solo admin/superadmin. Se verifica contra el
    proveedor antes de guardarla y jamás se devuelve."""
    bot = await _get_owned_chatbot(bot_id, payload, db)
    provider = bot.ai_provider.value
    if provider == "ollama":
        raise HTTPException(400, "Ollama no usa API key")
    key = (data.api_key or "").strip()
    if len(key) < 8 or len(key) > 512 or any(c.isspace() for c in key):
        raise HTTPException(400, "La API key no tiene un formato válido")
    try:
        await asyncio.wait_for(_fetch_live_models(provider, key), timeout=20)
    except Exception:
        # Sin detalle del error: podría reflejar la key. El log tampoco la incluye.
        logger.warning("bot_api_key_rejected", bot_id=bot_id, provider=provider, by=payload["sub"])
        raise HTTPException(400, f"{provider} rechazó la API key (o no se pudo verificar). Revisala e intentá de nuevo")
    bot.ai_api_key_encrypted = encrypt_secret(key)
    bot.ai_api_key_hint = key[-4:]
    bot.ai_api_key_updated_at = datetime.now(timezone.utc)
    bot.ai_api_key_updated_by = payload["sub"]
    await db.commit()
    logger.info("bot_api_key_set", bot_id=bot_id, provider=provider, by=payload["sub"], hint=key[-4:])
    return {"ok": True, "hint": key[-4:]}


@chatbots_router.delete("/{bot_id}/ai-key")
async def delete_bot_api_key(bot_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    bot.ai_api_key_encrypted = bot.ai_api_key_hint = None
    bot.ai_api_key_updated_at, bot.ai_api_key_updated_by = datetime.now(timezone.utc), payload["sub"]
    await db.commit()
    logger.info("bot_api_key_deleted", bot_id=bot_id, by=payload["sub"])
    return {"ok": True}


@chatbots_router.delete("/{bot_id}")
async def delete_chatbot(bot_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    await db.delete(bot)
    await db.commit()
    _delete_bot_image(bot_id, AVATARS_DIR)
    _delete_bot_image(bot_id, ORG_LOGOS_DIR)
    shutil.rmtree(os.path.join(BOT_FILES_DIR, bot_id), ignore_errors=True)
    shutil.rmtree(os.path.join(FORM_FILES_DIR, bot_id), ignore_errors=True)
    return {"ok": True}


# ─── Asignaciones (qué usuarios, además del dueño, tienen acceso a este bot) ───

class AssignmentCreate(BaseModel):
    user_id: str


@chatbots_router.get("/{bot_id}/assignments")
async def list_assignments(bot_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(User, ChatbotAssignment.id.label("assignment_id"))
        .join(ChatbotAssignment, ChatbotAssignment.user_id == User.id)
        .where(ChatbotAssignment.chatbot_id == bot_id)
        .order_by(User.username)
    )
    return [{"assignment_id": a_id, "user_id": u.id, "username": u.username,
             "email": u.email, "role": u.role.value} for u, a_id in result.all()]


@chatbots_router.post("/{bot_id}/assignments", status_code=201)
async def create_assignment(bot_id: str, data: AssignmentCreate, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    user = await db.get(User, data.user_id)
    if not user:
        raise HTTPException(404, "Usuario no encontrado")
    if user.id == bot.owner_id:
        raise HTTPException(409, "Ese usuario ya es el dueño del bot")
    existing = await _is_assigned(bot_id, data.user_id, db)
    if existing:
        raise HTTPException(409, "Ese usuario ya tiene acceso a este bot")
    assignment = ChatbotAssignment(chatbot_id=bot_id, user_id=data.user_id)
    db.add(assignment)
    await db.commit()
    return {"ok": True}


@chatbots_router.delete("/{bot_id}/assignments/{user_id}")
async def delete_assignment(bot_id: str, user_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(ChatbotAssignment).where(ChatbotAssignment.chatbot_id == bot_id, ChatbotAssignment.user_id == user_id)
    )
    assignment = result.scalar_one_or_none()
    if not assignment:
        raise HTTPException(404, "Asignación no encontrada")
    await db.delete(assignment)
    await db.commit()
    return {"ok": True}


# ─── Avatar del bot (imagen usada en el widget y la página de chat) ───

AVATAR_EXT_BY_MAGIC = {
    b"\x89PNG\r\n\x1a\n": "png",
    b"\xff\xd8\xff": "jpg",
    b"GIF87a": "gif",
    b"GIF89a": "gif",
}
MAX_AVATAR_SIZE_BYTES = 2 * 1024 * 1024  # 2MB
AVATARS_DIR = os.path.join("static", "avatars")
ORG_LOGOS_DIR = os.path.join("static", "org_logos")
BOT_FILES_DIR = os.path.join("static", "bot_files")  # ruta en disco
BOT_FILES_URL_PREFIX = "/static/bot_files"  # ruta pública (independiente de dónde se guarde en disco)

# Archivos de formularios del bot (ej. certificado médico): pueden ser sensibles, así que van
# AFUERA de static/ (nunca públicos) y se sirven solo por el endpoint autenticado de descarga.
FORM_FILES_DIR = os.path.join(settings.UPLOAD_DIR, "bot_forms")
FORM_FILE_SIGNATURES = {
    b"%PDF-": ("application/pdf", ".pdf"),
    b"\xff\xd8\xff": ("image/jpeg", ".jpg"),
    b"\x89PNG\r\n\x1a\n": ("image/png", ".png"),
}


def _sniff_form_file(content: bytes) -> Optional[tuple]:
    """Valida por firma real del archivo, no por el content-type que declara el navegador
    (mismo criterio que el resto de las subidas). None si no es ninguno de los tipos aceptados."""
    for sig, info in FORM_FILE_SIGNATURES.items():
        if content.startswith(sig):
            return info
    return None


IMAGE_EXTS = ("png", "jpg", "gif", "webp", "svg")


def _sniff_image_ext(content: bytes) -> Optional[str]:
    """Detecta el tipo real de imagen por sus primeros bytes — no confía en el
    Content-Type declarado por el cliente (trivial de falsificar)."""
    for magic, ext in AVATAR_EXT_BY_MAGIC.items():
        if content.startswith(magic):
            return ext
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    # SVG es texto XML, no tiene bytes mágicos fijos — se detecta buscando la etiqueta <svg.
    # Servido siempre vía <img src="...">, el navegador nunca ejecuta <script> dentro de un SVG así.
    if b"<svg" in content[:1024].lower():
        return "svg"
    return None


def _image_paths(directory: str, base_name: str):
    return [os.path.join(directory, f"{base_name}.{ext}") for ext in IMAGE_EXTS]


def _avatar_paths(bot_id: str):
    return _image_paths(AVATARS_DIR, bot_id)


async def _upload_bot_image(bot_id: str, file: UploadFile, directory: str, url_prefix: str, payload: dict, db: AsyncSession) -> str:
    """Valida y guarda una imagen asociada a un bot (avatar u logo de organismo),
    con nombre fijo por bot_id (pisa la anterior, sin acumular basura)."""
    content = await file.read()
    if len(content) > MAX_AVATAR_SIZE_BYTES:
        raise HTTPException(413, "Imagen demasiado grande (máx 2MB)")
    ext = _sniff_image_ext(content)
    if not ext:
        raise HTTPException(400, "Formato de imagen no reconocido (usá PNG, JPG, GIF, WEBP o SVG)")

    os.makedirs(directory, exist_ok=True)
    for old_path in _image_paths(directory, bot_id):
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except OSError as e:
                logger.warning("bot_image_delete_error", path=old_path, error=str(e))

    file_path = os.path.join(directory, f"{bot_id}.{ext}")
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content)
    return f"{url_prefix}/{bot_id}.{ext}"


def _delete_bot_image(bot_id: str, directory: str) -> None:
    for path in _image_paths(directory, bot_id):
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError as e:
                logger.warning("bot_image_delete_error", path=path, error=str(e))


@chatbots_router.post("/{bot_id}/avatar")
async def upload_bot_avatar(bot_id: str, file: UploadFile = File(...), payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    bot.bot_avatar_url = await _upload_bot_image(bot_id, file, AVATARS_DIR, "/static/avatars", payload, db)
    await db.commit()
    return {"avatar_url": bot.bot_avatar_url}


@chatbots_router.delete("/{bot_id}/avatar")
async def delete_bot_avatar(bot_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    _delete_bot_image(bot_id, AVATARS_DIR)
    bot.bot_avatar_url = None
    await db.commit()
    return {"ok": True}


@chatbots_router.post("/{bot_id}/org-logo")
async def upload_org_logo(bot_id: str, file: UploadFile = File(...), payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    bot.org_logo_url = await _upload_bot_image(bot_id, file, ORG_LOGOS_DIR, "/static/org_logos", payload, db)
    await db.commit()
    return {"org_logo_url": bot.org_logo_url}


@chatbots_router.delete("/{bot_id}/org-logo")
async def delete_org_logo(bot_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    _delete_bot_image(bot_id, ORG_LOGOS_DIR)
    bot.org_logo_url = None
    await db.commit()
    return {"ok": True}


# ─── Marca institucional global (logo del Gobierno, igual en todos los bots) ───

branding_router = APIRouter(prefix="/admin/branding", tags=["branding"])
BRANDING_DIR = os.path.join("static", "branding")
GOV_LOGO_EXTS = IMAGE_EXTS

# Logos globales de marca (los sube el superadmin, iguales en todos los bots):
#   gov_logo    -> header (Gobierno de Salta)
#   footer_logo -> pie del chat (Modernización)


def _branding_logo_url(name: str) -> Optional[str]:
    for ext in GOV_LOGO_EXTS:
        if os.path.exists(os.path.join(BRANDING_DIR, f"{name}.{ext}")):
            return f"/static/branding/{name}.{ext}"
    return None


def _gov_logo_url() -> Optional[str]:
    return _branding_logo_url("gov_logo")


def _footer_logo_url() -> Optional[str]:
    return _branding_logo_url("footer_logo")


def _remove_branding_logo(name: str) -> None:
    for ext in GOV_LOGO_EXTS:
        path = os.path.join(BRANDING_DIR, f"{name}.{ext}")
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError as e:
                logger.warning("branding_logo_delete_error", path=path, error=str(e))


async def _save_branding_logo(name: str, file: UploadFile) -> str:
    content = await file.read()
    if len(content) > MAX_AVATAR_SIZE_BYTES:
        raise HTTPException(413, "Imagen demasiado grande (máx 2MB)")
    ext = _sniff_image_ext(content)
    if not ext:
        raise HTTPException(400, "Formato de imagen no reconocido (usá PNG, JPG, GIF, WEBP o SVG)")
    os.makedirs(BRANDING_DIR, exist_ok=True)
    _remove_branding_logo(name)
    async with aiofiles.open(os.path.join(BRANDING_DIR, f"{name}.{ext}"), "wb") as f:
        await f.write(content)
    return f"/static/branding/{name}.{ext}"


@branding_router.get("/")
async def get_branding():
    """Público: la página de chat y el widget lo necesitan sin login."""
    return {"gov_logo_url": _gov_logo_url(), "footer_logo_url": _footer_logo_url()}


@branding_router.post("/gov-logo")
async def upload_gov_logo(file: UploadFile = File(...), payload: dict = Depends(require_role("superadmin"))):
    return {"gov_logo_url": await _save_branding_logo("gov_logo", file)}


@branding_router.delete("/gov-logo")
async def delete_gov_logo(payload: dict = Depends(require_role("superadmin"))):
    _remove_branding_logo("gov_logo")
    return {"ok": True}


@branding_router.post("/footer-logo")
async def upload_footer_logo(file: UploadFile = File(...), payload: dict = Depends(require_role("superadmin"))):
    return {"footer_logo_url": await _save_branding_logo("footer_logo", file)}


@branding_router.delete("/footer-logo")
async def delete_footer_logo(payload: dict = Depends(require_role("superadmin"))):
    _remove_branding_logo("footer_logo")
    return {"ok": True}


@chatbots_router.get("/{bot_id}/widget.js")
async def get_widget_script(bot_id: str, request: Request, key: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Bot no disponible")
    widget_config = bot.widget_config or {}
    forms_json = await _active_bot_forms_json(bot_id, db)
    # json.dumps escapa comillas, backslashes y </script — evita romper el contexto JS
    # con datos configurados por el admin del bot (bot_name, welcome_message, etc.)
    config_json = json.dumps({
        "botId": bot_id,
        "botName": bot.bot_name,
        "botAvatar": bot.bot_avatar_url,  # emoji o path "/static/avatars/..." (relativo a apiUrl)
        "govLogoUrl": _gov_logo_url(),  # path "/static/branding/..." (relativo a apiUrl) o null
        "footerLogoUrl": _footer_logo_url(),  # logo de Modernización (pie del chat), idem
        "orgLogoUrl": bot.org_logo_url,  # logo del organismo/secretaría dueña de este bot
        "suggestedQuestions": bot.suggested_questions or [],  # hasta 4 botones de ejemplo al inicio del chat
        "contactEmail": bot.contact_email or None,
        "contactWhatsapp": bot.contact_whatsapp or None,  # solo dígitos con código de país
        "allowUserUploads": bot.allow_user_uploads,  # permite subir un PDF en el chat
        "chatUploadMaxMb": settings.CHAT_UPLOAD_MAX_SIZE_MB if bot.allow_user_uploads else None,
        "forms": forms_json,  # formularios activos: el bot le pide estos datos al usuario
        "welcomeMessage": bot.welcome_message,
        "primaryColor": widget_config.get("primary_color", "#6c63ff"),
        "secondaryColor": widget_config.get("secondary_color", "#a78bfa"),
        "position": widget_config.get("position", "bottom-right"),
        "siteGuide": site_guide.public_targets(widget_config),  # guía del sitio: id → {title, page, selector} o null
        "requireLogin": bool(bot.require_login),  # chat privado: el widget pide usuario y contraseña antes de conversar
        "apiKey": key,  # si el bot tiene API keys activas, esta se manda como X-API-Key en cada mensaje
    }).replace("</", "<\\/")
    api_url_json = json.dumps(_public_api_url(request, widget_config.get("api_url"))).replace("</", "<\\/")
    # Versión = fecha de modificación de widget.js: cada deploy que lo cambia fuerza a los sitios
    # que ya lo tienen embebido (y cacheado) a bajar la versión nueva.
    try:
        widget_version = int(os.path.getmtime(os.path.join(os.path.dirname(__file__), "..", "..", "static", "widget.js")))
    except OSError:
        widget_version = 0
    script = f"""(function(){{
  var config = {config_json};
  config.apiUrl = window.MATRIABOT_API_URL || {api_url_json};
  var s = document.createElement('script');
  s.src = config.apiUrl + '/static/widget.js?v={widget_version}';
  s.onload = function(){{ window.Matriabot.init(config); }};
  document.head.appendChild(s);
}})();"""
    from fastapi.responses import Response
    return Response(content=script, media_type="application/javascript")


# ═══════════════════════════════════════════════════════════════
# API KEYS — restringen el chat público por origen/dominio (opcional)
# ═══════════════════════════════════════════════════════════════

api_keys_router = APIRouter(prefix="/chatbots/{bot_id}/api-keys", tags=["api-keys"])


@api_keys_router.get("/")
async def list_api_keys(bot_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(select(APIKey).where(APIKey.chatbot_id == bot_id).order_by(APIKey.created_at.desc()))
    keys = result.scalars().all()
    return [{"id": k.id, "name": k.name, "allowed_origins": k.allowed_origins or [],
             "is_active": k.is_active, "requests_count": k.requests_count,
             "last_used": k.last_used.isoformat() if k.last_used else None,
             "created_at": k.created_at.isoformat()} for k in keys]


@api_keys_router.post("/", status_code=201)
async def create_api_key(bot_id: str, data: APIKeyCreate, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    raw_key = f"rbk_{secrets.token_urlsafe(32)}"
    key = APIKey(chatbot_id=bot_id, key_hash=_hash_api_key(raw_key), name=data.name,
                 allowed_origins=data.allowed_origins or None)
    db.add(key)
    await db.commit()
    await db.refresh(key)
    return {"id": key.id, "name": key.name, "allowed_origins": key.allowed_origins or [],
            "api_key": raw_key}  # única vez que se devuelve el valor en texto plano


@api_keys_router.patch("/{key_id}")
async def update_api_key(bot_id: str, key_id: str, data: APIKeyUpdate, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    key = await db.get(APIKey, key_id)
    if not key or key.chatbot_id != bot_id:
        raise HTTPException(404, "API key no encontrada")
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(key, k, v)
    await db.commit()
    return {"ok": True}


@api_keys_router.delete("/{key_id}")
async def delete_api_key(bot_id: str, key_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    key = await db.get(APIKey, key_id)
    if not key or key.chatbot_id != bot_id:
        raise HTTPException(404, "API key no encontrada")
    await db.delete(key)
    await db.commit()
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# AI PROVIDERS — API keys globales por proveedor + caché de modelos
# ═══════════════════════════════════════════════════════════════

ai_providers_router = APIRouter(prefix="/admin/ai-providers", tags=["ai-providers"])

# Fallback curado: se usa si nunca se hizo un "actualizar modelos" (o si falla)
CURATED_MODELS = {
    "openai": ["gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "gpt-3.5-turbo", "gpt-5-search-api"],
    "anthropic": ["claude-sonnet-5", "claude-opus-5-5", "claude-fable-5-1", "claude-haiku-4-5-20251001"],
    "google": ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.5-flash"],
    "ollama": ["llama3", "llama3:70b", "mistral", "mixtral", "codellama"],
}

_ENV_API_KEYS = {
    "openai": lambda: settings.OPENAI_API_KEY,
    "anthropic": lambda: settings.ANTHROPIC_API_KEY,
    "google": lambda: settings.GOOGLE_API_KEY,
}


class ProviderConfigUpdate(BaseModel):
    api_key: Optional[str] = None   # "" para borrar la key guardada y volver a usar la de .env
    base_url: Optional[str] = None  # usado por Ollama


async def _get_provider_config(provider: str, db: AsyncSession) -> Optional[AIProviderConfig]:
    result = await db.execute(select(AIProviderConfig).where(AIProviderConfig.provider == provider))
    return result.scalar_one_or_none()


async def _get_or_create_provider_config(provider: str, db: AsyncSession) -> AIProviderConfig:
    cfg = await _get_provider_config(provider, db)
    if not cfg:
        cfg = AIProviderConfig(provider=provider)
        db.add(cfg)
        await db.flush()
    return cfg


def _resolve_provider_key(provider: str, cfg: Optional[AIProviderConfig]) -> str:
    if cfg and cfg.api_key_encrypted:
        return decrypt_secret(cfg.api_key_encrypted)
    getter = _ENV_API_KEYS.get(provider)
    return getter() if getter else ""


async def _fetch_live_models(provider: str, api_key: str, base_url: Optional[str] = None) -> List[str]:
    if provider == "openai":
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=api_key)
        resp = await client.models.list()
        return sorted({m.id for m in resp.data if "gpt" in m.id or m.id.startswith(("o1", "o3", "o4"))})

    if provider == "anthropic":
        import httpx
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                "https://api.anthropic.com/v1/models",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            )
            resp.raise_for_status()
            data = resp.json()
        return [m["id"] for m in data.get("data", [])]

    if provider == "google":
        import httpx
        models, page_token = [], None
        async with httpx.AsyncClient(timeout=15) as client:
            for _ in range(10):  # paginado
                resp = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers={"x-goog-api-key": api_key},
                    params={"pageSize": 100, **({"pageToken": page_token} if page_token else {})},
                )
                resp.raise_for_status()
                data = resp.json()
                models += [
                    m["name"].replace("models/", "")
                    for m in data.get("models", [])
                    if "generateContent" in m.get("supportedGenerationMethods", [])
                ]
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        return sorted(set(models))

    if provider == "ollama":
        import httpx
        url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{url}/api/tags")
            resp.raise_for_status()
            data = resp.json()
        return [m["name"] for m in data.get("models", [])]

    raise ValueError(f"Proveedor desconocido: {provider}")


@ai_providers_router.get("/")
async def list_ai_providers(payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AIProviderConfig))
    configs = {c.provider.value: c for c in result.scalars().all()}
    out = []
    for provider in CURATED_MODELS:
        cfg = configs.get(provider)
        has_db_key = bool(cfg and cfg.api_key_encrypted)
        has_env_key = bool(_ENV_API_KEYS.get(provider, lambda: "")())
        out.append({
            "provider": provider,
            "configured": has_db_key or has_env_key or provider == "ollama",
            "key_source": "db" if has_db_key else ("env" if has_env_key else None),
            "base_url": (cfg.base_url if cfg else None) or (settings.OLLAMA_BASE_URL if provider == "ollama" else None),
            "models": (cfg.models if cfg and cfg.models else None) or CURATED_MODELS[provider],
            "models_source": "cached" if (cfg and cfg.models) else "curated",
            "models_updated_at": cfg.models_updated_at.isoformat() if cfg and cfg.models_updated_at else None,
        })
    return out


@ai_providers_router.put("/{provider}")
async def update_ai_provider(provider: str, data: ProviderConfigUpdate, payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    if provider not in CURATED_MODELS:
        raise HTTPException(404, "Proveedor desconocido")
    cfg = await _get_or_create_provider_config(provider, db)
    if data.api_key is not None:
        cfg.api_key_encrypted = encrypt_secret(data.api_key) if data.api_key else None
    if data.base_url is not None:
        cfg.base_url = data.base_url or None
    await db.commit()
    return {"ok": True}


@ai_providers_router.post("/{provider}/refresh-models")
async def refresh_provider_models(provider: str, payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    if provider not in CURATED_MODELS:
        raise HTTPException(404, "Proveedor desconocido")
    cfg = await _get_or_create_provider_config(provider, db)
    api_key = _resolve_provider_key(provider, cfg)
    if provider != "ollama" and not api_key:
        raise HTTPException(400, "Configurá una API key para este proveedor antes de actualizar los modelos")
    try:
        models = await _fetch_live_models(provider, api_key, cfg.base_url)
    except Exception as e:
        logger.warning("ai_provider_refresh_failed", provider=provider, error=str(e))
        raise HTTPException(502, f"No se pudo consultar el proveedor: {e}")
    if not models:
        raise HTTPException(502, "El proveedor no devolvió ningún modelo")
    cfg.models = models
    cfg.models_updated_at = datetime.now(timezone.utc)
    await db.commit()
    return {"provider": provider, "models": models, "models_updated_at": cfg.models_updated_at.isoformat()}


@ai_providers_router.get("/{provider}/models")
async def get_provider_models(provider: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    if provider not in CURATED_MODELS:
        raise HTTPException(404, "Proveedor desconocido")
    cfg = await _get_provider_config(provider, db)
    models = (cfg.models if cfg and cfg.models else None) or CURATED_MODELS[provider]
    return {"provider": provider, "models": models, "source": "cached" if (cfg and cfg.models) else "curated"}


# ═══════════════════════════════════════════════════════════════
# DOCUMENTS
# ═══════════════════════════════════════════════════════════════

documents_router = APIRouter(prefix="/chatbots/{bot_id}/documents", tags=["documents"])

ALLOWED_MIMES = {
    "application/pdf", "text/plain",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@documents_router.get("/")
async def list_documents(bot_id: str, payload: dict = Depends(get_current_user_payload), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(Document).where(Document.chatbot_id == bot_id, Document.source != "knowledge_table")
        .order_by(Document.created_at.desc())
    )
    docs = result.scalars().all()
    return [{"id": d.id, "filename": d.original_filename, "status": d.status.value,
             "chunk_count": d.chunk_count, "page_count": d.page_count,
             "file_size": d.file_size, "created_at": d.created_at.isoformat(),
             "error_message": d.error_message} for d in docs]


def _safe_filename(name: str) -> str:
    """Aísla solo el nombre de archivo, sin componentes de ruta (evita path traversal)."""
    name = os.path.basename((name or "").replace("\\", "_")).lstrip(".")
    return name or "documento"


@documents_router.post("/", status_code=202)
async def upload_document(
    bot_id: str, background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    payload: dict = Depends(require_role("operator")),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_chatbot(bot_id, payload, db)
    if file.content_type not in ALLOWED_MIMES:
        raise HTTPException(400, f"Tipo no permitido: {file.content_type}")
    content = await file.read()
    if len(content) > settings.max_file_size_bytes:
        raise HTTPException(413, f"Archivo demasiado grande (máx {settings.MAX_FILE_SIZE_MB}MB)")
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    upload_dir_abs = os.path.abspath(settings.UPLOAD_DIR)
    safe_name = f"{uuid.uuid4()}_{_safe_filename(file.filename)}"
    file_path = os.path.join(settings.UPLOAD_DIR, safe_name)
    if os.path.dirname(os.path.abspath(file_path)) != upload_dir_abs:
        raise HTTPException(400, "Nombre de archivo inválido")
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content)
    doc = Document(chatbot_id=bot_id, filename=safe_name,
                   original_filename=file.filename, file_path=file_path,
                   file_size=len(content), mime_type=file.content_type,
                   uploaded_by=payload["sub"])
    db.add(doc)
    await db.commit()
    await db.refresh(doc)
    background_tasks.add_task(_process_doc_background, doc.id)
    return {"id": doc.id, "filename": file.filename, "status": "pending",
            "message": "Procesando en background"}


async def _process_doc_background(document_id: str):
    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        rag = RAGService(db)
        await rag.process_document(document_id)


@documents_router.delete("/{doc_id}")
async def delete_document(bot_id: str, doc_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    doc = await db.get(Document, doc_id)
    if not doc or doc.chatbot_id != bot_id:
        raise HTTPException(404, "Documento no encontrado")
    if doc.source == "knowledge_table":
        raise HTTPException(400, "Este documento pertenece a una base de conocimiento: se borra desde esa pestaña")
    await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc_id))
    if os.path.exists(doc.file_path):
        try:
            os.remove(doc.file_path)
        except OSError as e:
            logger.warning("file_delete_error", path=doc.file_path, error=str(e))
    await db.delete(doc)
    await db.commit()
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# BOT FILES — PDFs descargables (formularios, guías) que el bot ofrece por link. NO se
# chunkean ni se embeben (a diferencia de Document/RAG): title/description son lo que el bot
# lee para decidir cuál ofrecer cuando el usuario lo pide.
# ═══════════════════════════════════════════════════════════════

bot_files_router = APIRouter(prefix="/chatbots/{bot_id}/files", tags=["bot-files"])


@bot_files_router.get("/")
async def list_bot_files(bot_id: str, payload: dict = Depends(get_current_user_payload), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(select(BotFile).where(BotFile.chatbot_id == bot_id).order_by(BotFile.created_at.desc()))
    return [{
        "id": f.id, "title": f.title, "description": f.description,
        "original_filename": f.original_filename, "file_size": f.file_size,
        "url": f"{BOT_FILES_URL_PREFIX}/{bot_id}/{f.filename}",
        "created_at": f.created_at.isoformat(),
    } for f in result.scalars().all()]


@bot_files_router.post("/", status_code=201)
async def upload_bot_file(
    bot_id: str,
    title: str = Form(...),
    description: str = Form(""),
    file: UploadFile = File(...),
    payload: dict = Depends(require_role("operator")),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_chatbot(bot_id, payload, db)
    title = title.strip()
    if not title:
        raise HTTPException(400, "El título es obligatorio")
    if len(title) > 200:
        raise HTTPException(400, "El título es demasiado largo (máx 200 caracteres)")
    description = (description or "").strip()[:1000]

    content = await file.read()
    if len(content) > settings.max_file_size_bytes:
        raise HTTPException(413, f"Archivo demasiado grande (máx {settings.MAX_FILE_SIZE_MB}MB)")
    if not content:
        raise HTTPException(400, "El archivo está vacío")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(400, "Solo se aceptan archivos PDF")

    bot_dir = os.path.join(BOT_FILES_DIR, bot_id)
    os.makedirs(bot_dir, exist_ok=True)
    safe_name = f"{uuid.uuid4()}.pdf"
    async with aiofiles.open(os.path.join(bot_dir, safe_name), "wb") as f:
        await f.write(content)

    bf = BotFile(
        chatbot_id=bot_id, title=title, description=description or None,
        filename=safe_name, original_filename=_safe_filename(file.filename or "documento.pdf"),
        file_size=len(content), created_by=payload["sub"],
    )
    db.add(bf)
    await db.commit()
    await db.refresh(bf)
    logger.info("bot_file_uploaded", bot_id=bot_id, file_id=bf.id, title=title)
    return {
        "id": bf.id, "title": bf.title, "description": bf.description,
        "original_filename": bf.original_filename, "file_size": bf.file_size,
        "url": f"{BOT_FILES_URL_PREFIX}/{bot_id}/{bf.filename}",
        "created_at": bf.created_at.isoformat(),
    }


@bot_files_router.delete("/{file_id}")
async def delete_bot_file(bot_id: str, file_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    bf = await db.get(BotFile, file_id)
    if not bf or bf.chatbot_id != bot_id:
        raise HTTPException(404, "Archivo no encontrado")
    path = os.path.join(BOT_FILES_DIR, bot_id, bf.filename)
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError as e:
            logger.warning("bot_file_delete_error", path=path, error=str(e))
    await db.delete(bf)
    await db.commit()
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# BOT FORMS — formularios que arma el admin para pedirle datos al usuario final en el chat
# ═══════════════════════════════════════════════════════════════

MAX_FORM_FIELDS = 20
MAX_FORM_FILE_FIELDS = 3
EMAIL_FIELD_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _slugify_field_key(label: str, taken: set) -> str:
    """Nombre interno del campo (se usa para guardar la respuesta y en el multipart del envío):
    ASCII, sin espacios, único dentro del formulario. El admin solo ve/edita el label."""
    base = re.sub(r"[^a-z0-9]+", "_", (label or "campo").strip().lower()).strip("_") or "campo"
    key, i = base, 2
    while key in taken:
        key = f"{base}_{i}"
        i += 1
    taken.add(key)
    return key


class BotFormFieldIn(BaseModel):
    label: str
    field_type: FormFieldType
    required: bool = True
    help_text: Optional[str] = None

    @field_validator("label")
    @classmethod
    def _check_label(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("El campo necesita una etiqueta")
        if len(v) > 200:
            raise ValueError("La etiqueta es demasiado larga (máx 200 caracteres)")
        return v

    @field_validator("help_text")
    @classmethod
    def _check_help(cls, v):
        if v is None:
            return v
        v = v.strip()
        if len(v) > 300:
            raise ValueError("La ayuda del campo es demasiado larga (máx 300 caracteres)")
        return v or None


class BotFormCreate(BaseModel):
    """Se usa también para editar (PATCH): reemplaza título + campos completos, igual que
    suggested_questions — más simple y confiable que mergear campos parciales."""
    title: str
    description: Optional[str] = None
    success_message: Optional[str] = None
    is_active: bool = True
    fields: List[BotFormFieldIn] = []

    @field_validator("title")
    @classmethod
    def _check_title(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("El título es obligatorio")
        if len(v) > 200:
            raise ValueError("El título es demasiado largo (máx 200 caracteres)")
        return v

    @field_validator("description", "success_message")
    @classmethod
    def _check_text(cls, v):
        if v is None:
            return v
        v = v.strip()
        if len(v) > 2000:
            raise ValueError("El texto es demasiado largo (máx 2000 caracteres)")
        return v or None

    @field_validator("fields")
    @classmethod
    def _check_fields(cls, v):
        if len(v) > MAX_FORM_FIELDS:
            raise ValueError(f"Máximo {MAX_FORM_FIELDS} campos por formulario")
        if sum(1 for f in v if f.field_type == FormFieldType.file) > MAX_FORM_FILE_FIELDS:
            raise ValueError(f"Máximo {MAX_FORM_FILE_FIELDS} campos de archivo por formulario")
        return v


async def _active_bot_forms_json(bot_id: str, db: AsyncSession) -> list:
    """Formularios activos de un bot, listos para mandarle al widget/página de chat: solo lo que
    necesita el usuario final (sin created_at ni demás metadata de administración)."""
    result = await db.execute(
        select(BotForm).where(BotForm.chatbot_id == bot_id, BotForm.is_active == True)
        .options(selectinload(BotForm.fields)).order_by(BotForm.created_at)
    )
    return [{
        "id": f.id, "title": f.title, "description": f.description,
        "fields": [
            {"key": fl.key, "label": fl.label, "field_type": fl.field_type.value,
             "required": fl.required, "help_text": fl.help_text}
            for fl in sorted(f.fields, key=lambda x: x.order)
        ],
    } for f in result.scalars().all()]


def _serialize_bot_form(f: "BotForm") -> dict:
    return {
        "id": f.id, "chatbot_id": f.chatbot_id, "title": f.title,
        "description": f.description, "success_message": f.success_message,
        "is_active": f.is_active, "created_at": f.created_at.isoformat(),
        "fields": [
            {"key": fl.key, "label": fl.label, "field_type": fl.field_type.value,
             "required": fl.required, "help_text": fl.help_text}
            for fl in sorted(f.fields, key=lambda x: x.order)
        ],
    }


def _apply_bot_form(form: "BotForm", data: BotFormCreate, created_by: Optional[str] = None) -> None:
    form.title = data.title
    form.description = data.description
    form.success_message = data.success_message
    form.is_active = data.is_active
    if created_by is not None:
        form.created_by = created_by
    taken: set = set()
    form.fields = [
        BotFormField(key=_slugify_field_key(fl.label, taken), label=fl.label, field_type=fl.field_type,
                     required=fl.required, help_text=fl.help_text, order=i)
        for i, fl in enumerate(data.fields)
    ]


bot_forms_router = APIRouter(prefix="/chatbots/{bot_id}/forms", tags=["bot-forms"])


@bot_forms_router.get("/")
async def list_bot_forms(bot_id: str, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(BotForm).where(BotForm.chatbot_id == bot_id)
        .options(selectinload(BotForm.fields)).order_by(BotForm.created_at.desc())
    )
    return [_serialize_bot_form(f) for f in result.scalars().all()]


@bot_forms_router.post("/", status_code=201)
async def create_bot_form(bot_id: str, data: BotFormCreate, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    form = BotForm(chatbot_id=bot_id)
    _apply_bot_form(form, data, created_by=payload["sub"])
    db.add(form)
    await db.commit()
    await db.refresh(form, attribute_names=["fields"])
    logger.info("bot_form_created", bot_id=bot_id, form_id=form.id, fields=len(form.fields))
    return _serialize_bot_form(form)


@bot_forms_router.patch("/{form_id}")
async def update_bot_form(bot_id: str, form_id: str, data: BotFormCreate, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    form = await db.get(BotForm, form_id, options=[selectinload(BotForm.fields)])
    if not form or form.chatbot_id != bot_id:
        raise HTTPException(404, "Formulario no encontrado")
    _apply_bot_form(form, data)
    await db.commit()
    await db.refresh(form, attribute_names=["fields"])
    logger.info("bot_form_updated", bot_id=bot_id, form_id=form_id, fields=len(form.fields))
    return _serialize_bot_form(form)


@bot_forms_router.delete("/{form_id}")
async def delete_bot_form(bot_id: str, form_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    form = await db.get(BotForm, form_id)
    if not form or form.chatbot_id != bot_id:
        raise HTTPException(404, "Formulario no encontrado")
    sub_ids = (await db.execute(select(BotFormSubmission.id).where(BotFormSubmission.form_id == form_id))).scalars().all()
    for sid in sub_ids:
        shutil.rmtree(os.path.join(FORM_FILES_DIR, bot_id, sid), ignore_errors=True)
    await db.delete(form)
    await db.commit()
    return {"ok": True}


def _serialize_form_submission(s: "BotFormSubmission", bot_id: str, include_form_title: bool = False) -> dict:
    out = {
        "id": s.id, "form_id": s.form_id, "conversation_id": s.conversation_id,
        "data": s.data, "status": s.status.value,
        "files": [{
            "id": fl.id, "field_key": fl.field_key, "original_filename": fl.original_filename,
            "file_size": fl.file_size,
            "url": f"/api/v1/chatbots/{bot_id}/forms/{s.form_id}/submissions/{s.id}/files/{fl.id}",
        } for fl in s.files],
        "created_at": s.created_at.isoformat(),
        "resolved_at": s.resolved_at.isoformat() if s.resolved_at else None,
        "resolved_by": s.resolved_by,
        "resolved_by_username": s.resolver.username if s.resolver else None,
    }
    if include_form_title:
        out["form_title"] = s.form.title if s.form else None
    return out


@bot_forms_router.get("/{form_id}/submissions")
async def list_form_submissions(bot_id: str, form_id: str, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    form = await db.get(BotForm, form_id)
    if not form or form.chatbot_id != bot_id:
        raise HTTPException(404, "Formulario no encontrado")
    result = await db.execute(
        select(BotFormSubmission).where(BotFormSubmission.form_id == form_id)
        .options(selectinload(BotFormSubmission.files), selectinload(BotFormSubmission.resolver))
        .order_by(BotFormSubmission.created_at.desc())
    )
    return [_serialize_form_submission(s, bot_id) for s in result.scalars().all()]


class BotFormSubmissionUpdate(BaseModel):
    status: ContactRequestStatus


@bot_forms_router.patch("/{form_id}/submissions/{submission_id}")
async def update_form_submission(
    bot_id: str, form_id: str, submission_id: str, data: BotFormSubmissionUpdate,
    payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db),
):
    await _get_owned_chatbot(bot_id, payload, db)
    sub = await db.get(BotFormSubmission, submission_id)
    if not sub or sub.chatbot_id != bot_id or sub.form_id != form_id:
        raise HTTPException(404, "Respuesta no encontrada")
    sub.status = data.status
    if data.status == ContactRequestStatus.resolved:
        sub.resolved_by = payload["sub"]
        sub.resolved_at = datetime.now(timezone.utc)
    else:
        sub.resolved_by = None
        sub.resolved_at = None
    await db.commit()
    return {"ok": True}


@bot_forms_router.get("/{form_id}/submissions/{submission_id}/files/{file_id}")
async def download_form_submission_file(
    bot_id: str, form_id: str, submission_id: str, file_id: str,
    payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db),
):
    await _get_owned_chatbot(bot_id, payload, db)
    sub = await db.get(BotFormSubmission, submission_id)
    if not sub or sub.chatbot_id != bot_id or sub.form_id != form_id:
        raise HTTPException(404, "Archivo no encontrado")
    bf = await db.get(BotFormSubmissionFile, file_id)
    if not bf or bf.submission_id != submission_id:
        raise HTTPException(404, "Archivo no encontrado")
    path = os.path.join(FORM_FILES_DIR, bot_id, submission_id, bf.filename)
    if not os.path.exists(path):
        raise HTTPException(404, "El archivo ya no está disponible")
    return FileResponse(path, filename=bf.original_filename, media_type=bf.mime_type or "application/octet-stream")


admin_bot_forms_router = APIRouter(prefix="/admin/form-submissions", tags=["bot-forms"])


@admin_bot_forms_router.get("/")
async def list_all_form_submissions(
    status: Optional[ContactRequestStatus] = None,
    payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db),
):
    """Vista global para superadmin: respuestas de formularios de TODOS los bots."""
    query = (
        select(BotFormSubmission)
        .options(selectinload(BotFormSubmission.files), selectinload(BotFormSubmission.resolver),
                 selectinload(BotFormSubmission.form), selectinload(BotFormSubmission.chatbot))
        .order_by(BotFormSubmission.created_at.desc())
    )
    if status:
        query = query.where(BotFormSubmission.status == status)
    result = await db.execute(query)
    out = []
    for s in result.scalars().all():
        row = _serialize_form_submission(s, s.chatbot_id, include_form_title=True)
        row["chatbot_name"] = s.chatbot.name if s.chatbot else None
        out.append(row)
    return out


# ═══════════════════════════════════════════════════════════════
# KNOWLEDGE TABLES — base de conocimiento estructurada que arma el admin: columnas a elección,
# el bot la consulta para responder (se indexa como chunks más, junto con los documentos).
# ═══════════════════════════════════════════════════════════════

MAX_KNOWLEDGE_FIELDS = 20
KNOWLEDGE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _slugify_knowledge_key(label: str, taken: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (label or "campo").strip().lower()).strip("_") or "campo"
    key, i = base, 2
    while key in taken:
        key = f"{base}_{i}"
        i += 1
    taken.add(key)
    return key


def _validate_knowledge_value(field: "KnowledgeField", raw) -> str:
    """Valor limpio como string, o levanta ValueError con el mensaje para el admin. Vacío/None
    es válido (una fila puede tener celdas sin completar)."""
    value = "" if raw is None else str(raw).strip()
    if not value:
        return ""
    if len(value) > 500:
        raise ValueError(f"{field.label}: texto demasiado largo (máx 500 caracteres)")
    if field.field_type == KnowledgeFieldType.number:
        try:
            float(value.replace(",", "."))
        except ValueError:
            raise ValueError(f"{field.label}: tiene que ser un número")
    elif field.field_type == KnowledgeFieldType.email:
        if not KNOWLEDGE_EMAIL_RE.match(value):
            raise ValueError(f"{field.label}: el email no es válido")
    elif field.field_type == KnowledgeFieldType.date:
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"{field.label}: la fecha tiene que tener formato AAAA-MM-DD")
    return value


def _knowledge_row_text(table: "KnowledgeTable", data: dict) -> str:
    """Texto que representa la fila para la búsqueda del bot: nombre de la tabla + 'Etiqueta:
    valor' por cada campo cargado. Mismo criterio legible que usaría un humano leyendo la fila."""
    lines = [table.name] if table.name else []
    for f in sorted(table.fields, key=lambda x: x.order):
        v = (data or {}).get(f.key)
        if v:
            lines.append(f"{f.label}: {v}")
    return "\n".join(lines)


async def _sync_knowledge_row_chunk(db: AsyncSession, table: "KnowledgeTable", row: "KnowledgeRow") -> None:
    """Reembebe el texto de la fila y actualiza (o crea) el DocumentChunk que la representa.
    Misma key del bot y mismo registro de costo que la ingesta de documentos — reusa
    RAGService._embedder_for y record_usage, no un camino de embeddings aparte."""
    text_content = _knowledge_row_text(table, row.data)
    rag = RAGService(db)
    embedder = await rag._embedder_for(table.chatbot_id)
    vectors = await embedder.embed_texts([text_content])
    await record_usage(db, table.chatbot_id, embedding=embedder.tokens_used, cost_usd=embedder.cost_usd or 0.0)

    chunk = await db.get(DocumentChunk, row.chunk_id) if row.chunk_id else None
    if chunk:
        chunk.content = text_content
        chunk.embedding = vectors[0]
    else:
        chunk = DocumentChunk(
            document_id=table.document_id, chatbot_id=table.chatbot_id,
            content=text_content, chunk_index=0, embedding=vectors[0],
        )
        db.add(chunk)
        await db.flush()
        row.chunk_id = chunk.id


class KnowledgeFieldIn(BaseModel):
    label: str
    field_type: KnowledgeFieldType

    @field_validator("label")
    @classmethod
    def _check_label(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("El campo necesita una etiqueta")
        if len(v) > 200:
            raise ValueError("La etiqueta es demasiado larga (máx 200 caracteres)")
        return v


class KnowledgeTableCreate(BaseModel):
    name: str
    description: Optional[str] = None
    fields: List[KnowledgeFieldIn] = []

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("El nombre es obligatorio")
        if len(v) > 200:
            raise ValueError("El nombre es demasiado largo (máx 200 caracteres)")
        return v

    @field_validator("description")
    @classmethod
    def _check_description(cls, v):
        if v is None:
            return v
        v = v.strip()
        if len(v) > 2000:
            raise ValueError("La descripción es demasiado larga (máx 2000 caracteres)")
        return v or None

    @field_validator("fields")
    @classmethod
    def _check_fields(cls, v):
        if len(v) > MAX_KNOWLEDGE_FIELDS:
            raise ValueError(f"Máximo {MAX_KNOWLEDGE_FIELDS} campos por tabla")
        return v


class KnowledgeTableUpdate(BaseModel):
    name: str
    description: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _check_name(cls, v):
        v = (v or "").strip()
        if not v:
            raise ValueError("El nombre es obligatorio")
        if len(v) > 200:
            raise ValueError("El nombre es demasiado largo (máx 200 caracteres)")
        return v

    @field_validator("description")
    @classmethod
    def _check_description(cls, v):
        if v is None:
            return v
        v = v.strip()
        if len(v) > 2000:
            raise ValueError("La descripción es demasiado larga (máx 2000 caracteres)")
        return v or None


class KnowledgeRowIn(BaseModel):
    data: dict = {}


def _serialize_knowledge_table(t: "KnowledgeTable", row_count: int = None) -> dict:
    out = {
        "id": t.id, "chatbot_id": t.chatbot_id, "name": t.name, "description": t.description,
        "created_at": t.created_at.isoformat(),
        "fields": [
            {"key": f.key, "label": f.label, "field_type": f.field_type.value}
            for f in sorted(t.fields, key=lambda x: x.order)
        ],
    }
    if row_count is not None:
        out["row_count"] = row_count
    return out


def _serialize_knowledge_row(r: "KnowledgeRow", indexed_text: Optional[str] = None) -> dict:
    return {
        "id": r.id, "table_id": r.table_id, "data": r.data,
        "indexed_text": indexed_text,
        "created_at": r.created_at.isoformat(),
        "updated_at": r.updated_at.isoformat(),
    }


knowledge_router = APIRouter(prefix="/chatbots/{bot_id}/knowledge-tables", tags=["knowledge"])


@knowledge_router.get("/")
async def list_knowledge_tables(bot_id: str, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(KnowledgeTable).where(KnowledgeTable.chatbot_id == bot_id)
        .options(selectinload(KnowledgeTable.fields)).order_by(KnowledgeTable.created_at.desc())
    )
    tables = result.scalars().all()
    counts = dict((await db.execute(
        select(KnowledgeRow.table_id, func.count(KnowledgeRow.id))
        .where(KnowledgeRow.table_id.in_([t.id for t in tables])).group_by(KnowledgeRow.table_id)
    )).all()) if tables else {}
    return [_serialize_knowledge_table(t, counts.get(t.id, 0)) for t in tables]


@knowledge_router.post("/", status_code=201)
async def create_knowledge_table(bot_id: str, data: KnowledgeTableCreate, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    bot = await _get_owned_chatbot(bot_id, payload, db)
    # Document "virtual": agrupa los chunks de esta tabla, sin archivo real en disco.
    doc = Document(
        chatbot_id=bot_id, filename=f"kb_{uuid.uuid4()}", original_filename=f"Base de conocimiento: {data.name}",
        file_path="", file_size=0, mime_type="text/plain", status=DocumentStatus.ready,
        source="knowledge_table", uploaded_by=payload["sub"],
    )
    db.add(doc)
    await db.flush()

    table = KnowledgeTable(chatbot_id=bot_id, document_id=doc.id, name=data.name,
                           description=data.description, created_by=payload["sub"])
    taken: set = set()
    table.fields = [
        KnowledgeField(key=_slugify_knowledge_key(fl.label, taken), label=fl.label, field_type=fl.field_type, order=i)
        for i, fl in enumerate(data.fields)
    ]
    db.add(table)
    await db.commit()
    await db.refresh(table, attribute_names=["fields"])
    logger.info("knowledge_table_created", bot_id=bot_id, table_id=table.id, fields=len(table.fields))
    return _serialize_knowledge_table(table, 0)


@knowledge_router.patch("/{table_id}")
async def update_knowledge_table(bot_id: str, table_id: str, data: KnowledgeTableUpdate, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id, options=[selectinload(KnowledgeTable.fields)])
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    table.name = data.name
    table.description = data.description
    await db.commit()
    return _serialize_knowledge_table(table)


@knowledge_router.post("/{table_id}/fields", status_code=201)
async def add_knowledge_field(bot_id: str, table_id: str, data: KnowledgeFieldIn, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    """Solo agrega: no hay edición ni borrado de campos (ver KnowledgeField en models.py)."""
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id, options=[selectinload(KnowledgeTable.fields)])
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    if len(table.fields) >= MAX_KNOWLEDGE_FIELDS:
        raise HTTPException(400, f"Máximo {MAX_KNOWLEDGE_FIELDS} campos por tabla")
    taken = {f.key for f in table.fields}
    field = KnowledgeField(table_id=table_id, key=_slugify_knowledge_key(data.label, taken),
                           label=data.label, field_type=data.field_type, order=len(table.fields))
    db.add(field)
    await db.commit()
    await db.refresh(table, attribute_names=["fields"])
    return _serialize_knowledge_table(table)


@knowledge_router.delete("/{table_id}")
async def delete_knowledge_table(bot_id: str, table_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id)
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    doc = await db.get(Document, table.document_id)
    await db.delete(table)  # cascade: fields y rows
    if doc:
        await db.delete(doc)  # cascade: sus document_chunks (las filas indexadas)
    await db.commit()
    return {"ok": True}


@knowledge_router.get("/{table_id}/rows")
async def list_knowledge_rows(bot_id: str, table_id: str, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id)
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    result = await db.execute(select(KnowledgeRow).where(KnowledgeRow.table_id == table_id).order_by(KnowledgeRow.created_at))
    rows = result.scalars().all()
    chunk_ids = [r.chunk_id for r in rows if r.chunk_id]
    texts = {}
    if chunk_ids:
        texts = dict((await db.execute(select(DocumentChunk.id, DocumentChunk.content).where(DocumentChunk.id.in_(chunk_ids)))).all())
    return [_serialize_knowledge_row(r, texts.get(r.chunk_id)) for r in rows]


@knowledge_router.post("/{table_id}/rows", status_code=201)
async def create_knowledge_row(bot_id: str, table_id: str, data: KnowledgeRowIn, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id, options=[selectinload(KnowledgeTable.fields)])
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    clean = {}
    try:
        for f in table.fields:
            v = _validate_knowledge_value(f, (data.data or {}).get(f.key))
            if v:
                clean[f.key] = v
    except ValueError as e:
        raise HTTPException(400, str(e))

    row = KnowledgeRow(table_id=table_id, data=clean, created_by=payload["sub"])
    db.add(row)
    await db.flush()
    await _sync_knowledge_row_chunk(db, table, row)
    await db.commit()
    await db.refresh(row)
    logger.info("knowledge_row_created", bot_id=bot_id, table_id=table_id, row_id=row.id)
    return _serialize_knowledge_row(row, _knowledge_row_text(table, row.data))


@knowledge_router.patch("/{table_id}/rows/{row_id}")
async def update_knowledge_row(bot_id: str, table_id: str, row_id: str, data: KnowledgeRowIn, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id, options=[selectinload(KnowledgeTable.fields)])
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    row = await db.get(KnowledgeRow, row_id)
    if not row or row.table_id != table_id:
        raise HTTPException(404, "Fila no encontrada")
    clean = {}
    try:
        for f in table.fields:
            v = _validate_knowledge_value(f, (data.data or {}).get(f.key))
            if v:
                clean[f.key] = v
    except ValueError as e:
        raise HTTPException(400, str(e))

    row.data = clean
    await _sync_knowledge_row_chunk(db, table, row)
    await db.commit()
    await db.refresh(row)
    return _serialize_knowledge_row(row, _knowledge_row_text(table, row.data))


@knowledge_router.delete("/{table_id}/rows/{row_id}")
async def delete_knowledge_row(bot_id: str, table_id: str, row_id: str, payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    table = await db.get(KnowledgeTable, table_id)
    if not table or table.chatbot_id != bot_id:
        raise HTTPException(404, "Base de conocimiento no encontrada")
    row = await db.get(KnowledgeRow, row_id)
    if not row or row.table_id != table_id:
        raise HTTPException(404, "Fila no encontrada")
    if row.chunk_id:
        await db.execute(delete(DocumentChunk).where(DocumentChunk.id == row.chunk_id))
    await db.delete(row)
    await db.commit()
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# CHAT — GET sirve HTML, POST procesa mensaje
# ═══════════════════════════════════════════════════════════════

chat_router = APIRouter(prefix="/chat", tags=["chat"])

# HTML del chat embebido — se genera dinámicamente para no depender de archivos externos
CHAT_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{bot_name}</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #f8f8fc;
         height: 100vh; display: flex; flex-direction: column; overflow: hidden; }}
  :root {{ --color: {primary_color}; --color2: {secondary_color}; }}
  .header {{ background: linear-gradient(135deg, var(--color), var(--color2)); color: #fff; padding: 14px 20px;
             display: flex; align-items: center; gap: 12px; flex-shrink: 0; }}
  .gov-logo {{ height: 30px; width: auto; border-radius: 4px; flex-shrink: 0; }}
  .org-logo {{ height: 30px; width: auto; border-radius: 4px; flex-shrink: 0; }}
  .avatar {{ width: 38px; height: 38px; border-radius: 50%;
             background: rgba(255,255,255,0.2);
             display: flex; align-items: center; justify-content: center; font-size: 20px; }}
  .header-info h1 {{ font-size: 15px; font-weight: 600; }}
  .header-info p {{ font-size: 12px; opacity: 0.75; }}
  .messages {{ flex: 1; overflow-y: auto; padding: 20px;
               display: flex; flex-direction: column; gap: 14px; }}
  .messages::-webkit-scrollbar {{ width: 5px; }}
  .messages::-webkit-scrollbar-thumb {{ background: #ddd; border-radius: 3px; }}
  .msg {{ display: flex; gap: 10px; align-items: flex-end; }}
  .msg.user {{ flex-direction: row-reverse; }}
  .msg-av {{ width: 30px; height: 30px; border-radius: 50%; background: var(--color);
             display: flex; align-items: center; justify-content: center;
             font-size: 14px; color: #fff; flex-shrink: 0; }}
  .msg.user .msg-av {{ background: #e8e8f5; color: #555; }}
  .msg-content {{ max-width: 72%; min-width: 0; }}
  .bubble {{ padding: 11px 15px; border-radius: 18px;
             font-size: 14px; line-height: 1.5; overflow-wrap: anywhere; }}
  .msg.bot .bubble {{ background: {bot_bubble_color}; border-bottom-left-radius: 4px; color: #1a1a2e;
                      box-shadow: 0 1px 4px rgba(0,0,0,0.07); }}
  .msg.user .bubble {{ background: var(--color); color: #fff; border-bottom-right-radius: 4px; }}
  .bubble a {{ color: inherit; font-weight: 600; text-decoration: underline; }}
  .sources {{ margin-top: 8px; display: flex; flex-wrap: wrap; gap: 4px; }}
  .src {{ background: #f0f0f8; color: #666; font-size: 11px; padding: 3px 10px; border-radius: 20px; }}
  .msg-time {{ font-size: 10px; color: #bbb; margin-top: 7px; text-align: right; }}
  .typing {{ display: flex; align-items: center; gap: 4px; padding: 12px 15px;
             background: #fff; border-radius: 18px; border-bottom-left-radius: 4px;
             width: fit-content; box-shadow: 0 1px 4px rgba(0,0,0,0.07); }}
  .typing span {{ width: 7px; height: 7px; background: #bbb; border-radius: 50%;
                  animation: dot 1.4s infinite; }}
  .typing span:nth-child(2) {{ animation-delay: 0.2s; }}
  .typing span:nth-child(3) {{ animation-delay: 0.4s; }}
  @keyframes dot {{ 0%,80%,100% {{ transform:scale(0.6); opacity:0.4; }}
                    40% {{ transform:scale(1); opacity:1; }} }}
  .input-area {{ background: #fff; border-top: 1px solid #eee;
                 padding: 14px 20px; display: flex; gap: 10px; align-items: flex-end;
                 flex-shrink: 0; }}
  #inp {{ flex:1; border: 1.5px solid #e8e8f0; border-radius: 22px;
          padding: 10px 16px; font-size: 14px; outline: none; resize: none;
          font-family: inherit; max-height: 110px; line-height: 1.4;
          transition: border-color 0.15s; }}
  #inp:focus {{ border-color: var(--color); }}
  #send {{ width: 42px; height: 42px; border-radius: 50%; background: var(--color);
           border: none; cursor: pointer; display: flex; align-items: center;
           justify-content: center; transition: filter 0.15s, transform 0.15s;
           flex-shrink: 0; }}
  #send:hover {{ filter: brightness(1.1); transform: scale(1.05); }}
  #send svg {{ width: 16px; height: 16px; }}
  #attach-btn {{
    width: 42px; height: 42px; border-radius: 50%; flex-shrink: 0;
    background: #f0f0f5; border: none; cursor: pointer; font-size: 17px;
    display: flex; align-items: center; justify-content: center; transition: background 0.15s;
  }}
  #attach-btn:hover {{ background: #e5e5ef; }}
  #attach-btn:disabled {{ opacity: 0.5; cursor: wait; }}
  /* El logo de Modernización es blanco: va sobre el mismo degradé del header */
  .footer-logo {{ background: linear-gradient(135deg, var(--color), var(--color2)); padding: 10px 16px;
                  display: flex; justify-content: center; align-items: center; flex-shrink: 0; }}
  .footer-logo img {{ max-height: 28px; max-width: 75%; width: auto; object-fit: contain; display: block; }}
  .suggestions {{ display: flex; flex-direction: column; gap: 8px; padding: 0 20px 4px 58px; }}
  .suggestion-btn {{ align-self: flex-start; background: #fff; border: 1.5px solid var(--color);
                     color: var(--color); border-radius: 14px; padding: 8px 14px; font-size: 13px;
                     text-align: left; cursor: pointer; transition: background 0.15s, color 0.15s; }}
  .suggestion-btn:hover {{ background: var(--color); color: #fff; }}
  .header {{ position: relative; }}
  #help-btn {{ background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff;
               width: 32px; height: 32px; border-radius: 50%; font-size: 15px; flex-shrink: 0;
               display: flex; align-items: center; justify-content: center; transition: background 0.15s; }}
  #help-btn:hover {{ background: rgba(255,255,255,0.3); }}
  #help-menu {{
    display: none; position: absolute; top: 58px; right: 16px; background: #fff;
    border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,0.18); overflow: hidden;
    min-width: 220px; z-index: 5;
  }}
  #help-menu.open {{ display: block; }}
  #help-menu a, #help-menu button {{
    display: flex; align-items: center; gap: 10px; padding: 12px 14px; font-size: 13px;
    color: #333; text-decoration: none; border-bottom: 1px solid #f0f0f5;
    background: none; border-left: none; border-right: none; border-top: none;
    width: 100%; text-align: left; cursor: pointer; font-family: inherit;
  }}
  #help-menu a:last-child, #help-menu button:last-child {{ border-bottom: none; }}
  #help-menu a:hover, #help-menu button:hover {{ background: #f8f8fc; }}
  .contact-prompt {{ margin-top: 6px; font-size: 11px; color: #999; }}
  .contact-chips {{ display: flex; gap: 6px; margin-top: 5px; flex-wrap: wrap; }}
  .contact-chip {{
    display: inline-flex; align-items: center; gap: 4px; background: #fff;
    border: 1.5px solid var(--color); color: var(--color); border-radius: 12px;
    padding: 5px 10px; font-size: 11.5px; text-decoration: none; cursor: pointer;
    font-family: inherit; transition: background 0.15s, color 0.15s;
  }}
  .contact-chip:hover {{ background: var(--color); color: #fff; }}

  /* Formulario "hablar con una persona" */
  #contact-form {{
    display: none; position: fixed; inset: 0; background: #fff; z-index: 20;
    flex-direction: column;
  }}
  #contact-form.open {{ display: flex; }}
  .cf-header {{
    background: linear-gradient(135deg, var(--color), var(--color2)); color: #fff;
    padding: 14px 20px; display: flex; align-items: center; justify-content: space-between;
    flex-shrink: 0; font-size: 15px; font-weight: 600;
  }}
  .cf-header button {{
    background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff;
    width: 28px; height: 28px; border-radius: 50%; font-size: 14px;
    display: flex; align-items: center; justify-content: center;
  }}
  .cf-body {{ padding: 20px; overflow-y: auto; flex: 1; max-width: 480px; width: 100%; margin: 0 auto; box-sizing: border-box; }}
  .cf-body label {{ display: block; font-size: 13px; font-weight: 600; color: #555; margin-bottom: 5px; margin-top: 16px; }}
  .cf-body label:first-child {{ margin-top: 0; }}
  .cf-body input, .cf-body textarea {{
    width: 100%; box-sizing: border-box; padding: 10px 13px; border: 1.5px solid #e5e5ef;
    border-radius: 8px; font-size: 14px; font-family: inherit; outline: none; resize: vertical;
  }}
  .cf-body input:focus, .cf-body textarea:focus {{ border-color: var(--color); }}
  .cf-hint {{ font-size: 12px; color: #999; margin-top: 12px; }}
  .cf-error {{ font-size: 12.5px; color: #ef4444; margin-top: 12px; display: none; }}
  .cf-error.show {{ display: block; }}
  .cf-submit {{
    width: 100%; margin-top: 16px; background: var(--color); color: #fff;
    border: none; border-radius: 8px; padding: 13px; font-size: 14px; font-weight: 600;
    cursor: pointer; transition: filter 0.15s;
  }}
  .cf-submit:hover {{ filter: brightness(1.08); }}
  .cf-submit:disabled {{ opacity: 0.6; cursor: wait; }}
  .cf-wa {{ display: block; text-align: center; margin-top: 12px; font-size: 13px; color: var(--color); text-decoration: none; }}
  .cf-wa:hover {{ text-decoration: underline; }}
  /* Chat privado: pantalla de ingreso que tapa el chat hasta que el usuario inicia sesión */
  #login-overlay {{ position: fixed; inset: 0; z-index: 100; background: #f8f8fc; display: none;
                    align-items: center; justify-content: center; padding: 20px; overflow-y: auto; }}
  #login-overlay.open {{ display: flex; }}
  .login-card {{ width: 100%; max-width: 340px; background: #fff; border-radius: 16px; padding: 26px 22px;
                 box-shadow: 0 4px 24px rgba(0,0,0,0.08); text-align: center; }}
  .login-card .avatar {{ margin: 0 auto 10px; }}
  .login-card h2 {{ font-size: 17px; color: #222; margin-bottom: 4px; }}
  .login-card p {{ font-size: 13px; color: #666; margin-bottom: 18px; }}
  .login-card label {{ display: block; text-align: left; font-size: 12px; font-weight: 600; color: #555; margin: 10px 0 4px; }}
  .login-card input {{ width: 100%; padding: 10px 12px; border: 1px solid #ddd; border-radius: 10px;
                       font-size: 14px; font-family: inherit; outline: none; }}
  .login-card input:focus {{ border-color: var(--color); }}
  .login-error {{ color: #c0392b; font-size: 13px; min-height: 18px; margin-top: 10px; text-align: left; }}
  .login-submit {{ width: 100%; margin-top: 6px; padding: 11px; border: none; border-radius: 10px; cursor: pointer;
                   background: var(--color); color: #fff; font-size: 14px; font-weight: 600; font-family: inherit; }}
  .login-submit:disabled {{ opacity: 0.6; cursor: wait; }}
  #logout-btn {{ background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff; border-radius: 14px;
                 padding: 5px 12px; font-size: 12px; font-family: inherit; display: none; }}
  #logout-btn:hover {{ background: rgba(255,255,255,0.3); }}
  .login-note {{ font-size: 11px; color: #888; margin-top: 14px; line-height: 1.4; }}
  #history-btn {{ background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff; border-radius: 14px;
                  padding: 5px 10px; font-size: 13px; font-family: inherit; display: none; }}
  #history-btn:hover {{ background: rgba(255,255,255,0.3); }}
  /* Historial del usuario (chat privado): lista de sus conversaciones, debajo de la cabecera */
  #history-panel {{ position: fixed; left: 0; right: 0; bottom: 0; top: 64px; z-index: 90; background: #f8f8fc;
                    display: none; flex-direction: column; }}
  #history-panel.open {{ display: flex; }}
  .history-top {{ display: flex; align-items: center; gap: 10px; padding: 12px 16px; background: #fff; border-bottom: 1px solid #eee; }}
  .history-top strong {{ flex: 1; font-size: 14px; color: #222; }}
  .history-top button {{ border: none; cursor: pointer; font-family: inherit; font-size: 12px; border-radius: 14px; padding: 6px 12px; }}
  #history-new {{ background: var(--color); color: #fff; font-weight: 600; }}
  #history-close {{ background: #eee; color: #444; }}
  #history-list {{ flex: 1; overflow-y: auto; padding: 12px 16px; display: flex; flex-direction: column; gap: 8px; }}
  .history-item {{ text-align: left; background: #fff; border: 1px solid #e5e5ef; border-radius: 12px; padding: 10px 12px;
                   cursor: pointer; font-family: inherit; }}
  .history-item:hover {{ border-color: var(--color); }}
  .history-item .t {{ display: block; font-size: 13px; color: #222; overflow-wrap: anywhere; }}
  .history-item .d {{ display: block; font-size: 11px; color: #888; margin-top: 3px; }}
  .history-empty {{ text-align: center; color: #888; font-size: 13px; padding: 24px 0; }}
</style>
</head>
<body>
<div class="header">
  {gov_logo_html}
  {org_logo_html}
  <div class="avatar">{avatar}</div>
  <div class="header-info">
    <h1>{bot_name}</h1>
    <p>● En línea</p>
  </div>
  <button type="button" id="history-btn" title="Mis conversaciones" aria-label="Mis conversaciones">🕘</button>
  <button type="button" id="logout-btn">Salir</button>
  {help_button_html}
</div>
{help_menu_html}
{contact_form_html}
{bot_form_html}
<div class="messages" id="msgs"></div>
<div class="input-area">
  {attach_button_html}
  <textarea id="inp" placeholder="Escribe tu mensaje..." rows="1" maxlength="2000"></textarea>
  <button id="send">
    <svg fill="none" stroke="#fff" stroke-width="2" viewBox="0 0 24 24">
      <line x1="22" y1="2" x2="11" y2="13"></line>
      <polygon points="22 2 15 22 11 13 2 9 22 2"></polygon>
    </svg>
  </button>
</div>
{footer_logo_html}
<div id="login-overlay" role="dialog" aria-modal="true" aria-labelledby="login-title">
  <form class="login-card" id="login-form" autocomplete="on">
    <div class="avatar">{avatar}</div>
    <h2 id="login-title">{bot_name}</h2>
    <p>Este asistente es privado. Ingresá con tu usuario y contraseña.</p>
    <label for="login-user">Usuario</label>
    <input type="text" id="login-user" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="100" required>
    <label for="login-pass">Contraseña</label>
    <input type="password" id="login-pass" name="password" autocomplete="current-password" maxlength="128" required>
    <div class="login-error" id="login-error" role="alert"></div>
    <button type="submit" class="login-submit" id="login-submit">Ingresar</button>
    <div class="login-note">Tus conversaciones quedan registradas y pueden ser revisadas por los administradores del servicio.</div>
  </form>
</div>
<div id="history-panel" role="dialog" aria-label="Mis conversaciones">
  <div class="history-top">
    <strong>Mis conversaciones</strong>
    <button type="button" id="history-new">＋ Nueva</button>
    <button type="button" id="history-close">Cerrar</button>
  </div>
  <div id="history-list"></div>
</div>
<script>
const API = {api_url_js};
const BOT_ID = {bot_id_js};
const API_KEY = {api_key_js};
const CONTACT_EMAIL = {contact_email_js};
const CONTACT_WHATSAPP = {contact_whatsapp_js};
const BOT_NAME_JS = {bot_name_js};
const CHAT_UPLOAD_MAX_MB = {chat_upload_max_mb_js};
const newSessionId = () => "pg_" + Math.random().toString(36).slice(2) + Date.now().toString(36);
let SESSION = newSessionId();
let busy = false;

// ── Chat privado (bots con login): token de sesión por bot, solo en esta pestaña ──────────────
const REQUIRE_LOGIN = {require_login_js};
const TOKEN_KEY = "matriabot_chat_token_" + BOT_ID;
let authToken = null;
try {{ authToken = sessionStorage.getItem(TOKEN_KEY); }} catch (e) {{}}
function saveToken(t) {{
  // Al salir (o vencerse la sesión) se borra lo que quedó en pantalla: en una computadora compartida
  // la persona siguiente no tiene que ver el chat de la anterior.
  if (!t && authToken) {{ closeHistory(); resetChat(); }}
  authToken = t;
  try {{ t ? sessionStorage.setItem(TOKEN_KEY, t) : sessionStorage.removeItem(TOKEN_KEY); }} catch (e) {{}}
  const on = REQUIRE_LOGIN && t;
  document.getElementById("logout-btn").style.display = on ? "inline-block" : "none";
  document.getElementById("history-btn").style.display = on ? "inline-block" : "none";
}}
function resetChat() {{
  document.getElementById("msgs").innerHTML = "";
  SESSION = newSessionId();
  addMsg("bot", {welcome_message_js});
  renderSuggestions();
}}
function closeHistory() {{ document.getElementById("history-panel").classList.remove("open"); }}
async function openHistory() {{
  const panel = document.getElementById("history-panel"), list = document.getElementById("history-list");
  panel.style.top = document.querySelector(".header").offsetHeight + "px";
  list.innerHTML = '<div class="history-empty">Cargando…</div>';
  panel.classList.add("open");
  try {{
    const res = await chatFetch(`${{API}}/api/v1/chat/${{BOT_ID}}/conversations`, {{ headers: API_KEY ? {{ "X-API-Key": API_KEY }} : {{}} }});
    if (!res.ok) throw new Error();
    const convs = await res.json();
    list.innerHTML = convs.length ? convs.map(c =>
      `<button type="button" class="history-item" data-id="${{esc(c.id)}}"><span class="t">${{esc(c.title)}}</span>` +
      `<span class="d">${{esc(new Date(c.last_activity).toLocaleString("es"))}} · ${{c.total_messages}} mensajes</span></button>`
    ).join("") : '<div class="history-empty">Todavía no tenés conversaciones guardadas.</div>';
  }} catch (e) {{
    if (authToken) list.innerHTML = '<div class="history-empty">No se pudo cargar el historial. Probá de nuevo.</div>';
  }}
}}
async function loadConversation(id) {{
  try {{
    const res = await chatFetch(`${{API}}/api/v1/chat/${{BOT_ID}}/conversations/${{encodeURIComponent(id)}}`, {{ headers: API_KEY ? {{ "X-API-Key": API_KEY }} : {{}} }});
    if (!res.ok) throw new Error();
    const conv = await res.json();
    document.getElementById("msgs").innerHTML = "";
    SESSION = conv.session_id;  // seguir escribiendo continúa ESTA conversación
    conv.messages.forEach(m => addMsg(m.role === "assistant" ? "bot" : "user", m.content, [], false, m.created_at));
    closeHistory();
    document.getElementById("inp").focus();
  }} catch (e) {{
    document.getElementById("history-list").insertAdjacentHTML("afterbegin", '<div class="history-empty">No se pudo abrir la conversación.</div>');
  }}
}}
document.getElementById("history-btn").addEventListener("click", openHistory);
document.getElementById("history-close").addEventListener("click", closeHistory);
document.getElementById("history-new").addEventListener("click", () => {{ resetChat(); closeHistory(); }});
document.getElementById("history-list").addEventListener("click", ev => {{
  const item = ev.target.closest(".history-item");
  if (item) loadConversation(item.dataset.id);
}});
function showLogin(msg) {{
  document.getElementById("login-error").textContent = msg || "";
  document.getElementById("login-overlay").classList.add("open");
  document.getElementById("login-user").focus();
}}
function hideLogin() {{ document.getElementById("login-overlay").classList.remove("open"); }}
// Todos los pedidos al chat pasan por acá: agrega el token y, si el servidor dice que la sesión
// venció o no existe (401), vuelve a pedir el ingreso.
async function chatFetch(url, opts = {{}}) {{
  const headers = {{ ...(opts.headers || {{}}) }};
  if (authToken) headers["Authorization"] = "Bearer " + authToken;
  const res = await fetch(url, {{ ...opts, headers }});
  if (res.status === 401 && REQUIRE_LOGIN) {{
    saveToken(null);
    showLogin("Tu sesión venció. Ingresá de nuevo.");
  }}
  return res;
}}
document.getElementById("login-form").addEventListener("submit", async ev => {{
  ev.preventDefault();
  const btn = document.getElementById("login-submit"), err = document.getElementById("login-error");
  btn.disabled = true; err.textContent = "";
  try {{
    const headers = {{ "Content-Type": "application/json" }};
    if (API_KEY) headers["X-API-Key"] = API_KEY;
    const res = await fetch(`${{API}}/api/v1/chat/${{BOT_ID}}/login`, {{
      method: "POST", headers,
      body: JSON.stringify({{ username: document.getElementById("login-user").value,
                              password: document.getElementById("login-pass").value }})
    }});
    const data = await res.json().catch(() => ({{}}));
    if (!res.ok) {{ err.textContent = data.detail || "No se pudo ingresar. Probá de nuevo."; return; }}
    document.getElementById("login-pass").value = "";
    saveToken(data.token);
    hideLogin();
    document.getElementById("inp").focus();
  }} catch (e) {{
    err.textContent = "No se pudo conectar. Probá de nuevo en unos minutos.";
  }} finally {{ btn.disabled = false; }}
}});
document.getElementById("logout-btn").addEventListener("click", () => {{
  saveToken(null);
  showLogin("");
}});
if (REQUIRE_LOGIN) {{
  saveToken(authToken);  // muestra "Salir" si ya había sesión en esta pestaña
  if (!authToken) showLogin("");
}}

function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, c => (
    {{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]
  ));
}}

// Convierte en links lo que el bot escribe en el texto: enlaces markdown [texto](url) (los
// recursos descargables que arma el backend), URLs sueltas, correos y teléfonos/WhatsApp.
// Corre DESPUÉS de esc(), así solo linkea texto ya escapado. Es UN solo replace con alternativas
// (markdown | URL | correo | teléfono): un trozo ya linkeado no se vuelve a linkear adentro.
// Una URL relativa ("/static/...") se resuelve con API, igual que bot_avatar_url.
const LINK_RE = /\[([^\[\]]+)\]\((\/[^\s()]+|(?:https?:\/\/|tel:|mailto:)[^\s()]+)\)|(https?:\/\/[^\s<>()]+)|([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{{2,}})|(\(?\+?\d[\d\s().-]{{7,}}\d)/g;
function linkify(escapedHtml) {{
  const a = (href, text) => `<a href="${{href}}" target="_blank" rel="noopener">${{text}}</a>`;
  return escapedHtml.replace(LINK_RE, (m, mdText, mdUrl, url, email, phone, offset, whole) => {{
    if (mdUrl) return a(mdUrl.startsWith("/") ? API + mdUrl : mdUrl, mdText);  // tel:/mailto:/https: tal cual; nunca javascript: (el regex no lo acepta)
    if (url) {{
      // la puntuación y las comillas escapadas del final de la oración no son parte del link
      const clean = url.replace(/(?:&quot;|&#39;|&gt;|[.,;:!?])+$/, "");
      return a(clean, clean) + url.slice(clean.length);
    }}
    if (email) return a("mailto:" + email, email);
    if (phone) {{
      const digits = phone.replace(/\D/g, "");
      if (digits.length < 9 || digits.length > 15) return m;  // no es un teléfono (fechas, rangos, etc.)
      const wa = /(whats\s?app|wsp|wpp)/i.test(whole.slice(Math.max(0, offset - 40), offset));
      if (wa && phone.includes("+")) return a("https://wa.me/" + digits, phone);
      return a("tel:" + (phone.includes("+") ? "+" : "") + digits, phone);
    }}
    return m;
  }});
}}

// Negrita estilo markdown/WhatsApp (**texto** y *texto*) y viñetas "* " al inicio de línea. Corre
// sobre el HTML ya escapado y linkeado: los hrefs no llevan "*", y exigir un carácter no espacio
// pegado a cada asterisco evita confundir la viñeta "* " con una apertura de negrita.
function fmtText(html) {{
  return html
    .replace(/(^|\\n)[*-] /g, "$1• ")
    .replace(/(^|[^\w*])\*\*([^\s*](?:[^*\\n]*[^\s*])?)\*\*/g, "$1<strong>$2</strong>")
    .replace(/(^|[^\w*])\*([^\s*](?:[^*\\n]*[^\s*])?)\*/g, "$1<strong>$2</strong>");
}}

// Chips de contacto inline, debajo de un mensaje puntual donde el bot no encontró la
// respuesta (suggest_contact del backend). Vacío si el bot no tiene contacto configurado.
function contactChipsHtml() {{
  if (!CONTACT_EMAIL && !CONTACT_WHATSAPP) return "";
  const items = ['<button type="button" class="contact-chip contact-form-btn">📝 Formulario</button>'];
  if (CONTACT_WHATSAPP) {{
    items.push(`<a class="contact-chip" href="https://wa.me/${{CONTACT_WHATSAPP}}" target="_blank" rel="noopener">🟢 WhatsApp</a>`);
  }}
  return `<div class="contact-prompt">¿No era lo que buscabas?<div class="contact-chips">${{items.join("")}}</div></div>`;
}}

function addMsg(role, content, sources, suggestContact, at) {{
  const m = document.getElementById("msgs");
  const time = (at ? new Date(at) : new Date()).toLocaleTimeString("es", {{hour:"2-digit",minute:"2-digit"}});
  const srcs = (sources||[]).map(s=>`<span class="src">📎 ${{esc(s)}}</span>`).join("");
  const contact = suggestContact ? contactChipsHtml() : "";
  const d = document.createElement("div");
  d.className = "msg " + role;
  d.innerHTML = `<div class="msg-av">${{role==="bot"?"{avatar_js}":"👤"}}</div>
    <div class="msg-content"><div class="bubble">${{fmtText(linkify(esc(content))).replace(/\\n/g,"<br>")}}${{srcs?`<div class="sources">${{srcs}}</div>`:""}}</div>
    <div class="msg-time">${{time}}</div>${{contact}}</div>`;
  m.appendChild(d);
  m.scrollTop = m.scrollHeight;
}}

// Mensaje de bienvenida
addMsg("bot", {welcome_message_js});

// Preguntas de ejemplo: botones para arrancar la charla sin tener que escribir
const SUGGESTED_QUESTIONS = {suggested_questions_js};
function renderSuggestions() {{
  if (!SUGGESTED_QUESTIONS.length) return;
  const wrap = document.createElement("div");
  wrap.className = "suggestions";
  wrap.id = "suggestions";
  wrap.innerHTML = SUGGESTED_QUESTIONS.map(q =>
    `<button type="button" class="suggestion-btn">${{esc(q)}}</button>`
  ).join("");
  document.getElementById("msgs").appendChild(wrap);
  // Al tocar una sugerencia se copia al campo de texto (para editarla o completarla) y NO se envía
  wrap.querySelectorAll(".suggestion-btn").forEach((btn, i) => {{
    btn.addEventListener("click", () => {{
      const inp = document.getElementById("inp");
      inp.value = SUGGESTED_QUESTIONS[i];
      inp.style.height = "auto";
      inp.style.height = Math.min(inp.scrollHeight, 110) + "px";
      inp.focus();
    }});
  }});
}}
renderSuggestions();

async function send() {{
  const inp = document.getElementById("inp");
  const txt = inp.value.trim();
  if (!txt || busy) return;
  inp.value = ""; inp.style.height = "auto";
  addMsg("user", txt);
  // Typing indicator
  const m = document.getElementById("msgs");
  const t = document.createElement("div");
  t.id = "typing"; t.className = "msg bot";
  t.innerHTML = `<div class="msg-av">{avatar_js}</div><div class="typing"><span></span><span></span><span></span></div>`;
  m.appendChild(t); m.scrollTop = m.scrollHeight;
  busy = true;
  try {{
    const headers = {{"Content-Type": "application/json"}};
    if (API_KEY) headers["X-API-Key"] = API_KEY;
    const res = await chatFetch(`${{API}}/api/v1/chat/${{BOT_ID}}`, {{
      method: "POST", headers,
      body: JSON.stringify({{message: txt, session_id: SESSION}})
    }});
    // Si la respuesta no es JSON válido (ej. una página de error de un proxy por timeout),
    // res.json() tira acá y cae al catch de abajo — ahí no hay "detail" curado, por eso ese
    // caso usa el mensaje genérico (nunca el error técnico crudo).
    const data = await res.json();
    document.getElementById("typing")?.remove();
    if (!res.ok) {{
      // Mensaje curado del backend (ej. "no disponible", límite mensual): sí es seguro mostrarlo.
      addMsg("bot", data.detail || "Error del servidor", [], true);
      return;
    }}
    addMsg("bot", data.answer, data.sources, data.suggest_contact);
  }} catch(e) {{
    document.getElementById("typing")?.remove();
    // Fallo de red o respuesta no-JSON (ej. timeout del proxy): mensaje genérico, nunca el
    // texto técnico del error — y se ofrece el contacto humano si el bot lo tiene configurado.
    addMsg("bot", "Uy, tuve un problema técnico y no pude responder. Probá de nuevo en unos minutos.", [], true);
  }} finally {{ busy = false; }}
}}

async function uploadPdf(file) {{
  if (busy) return;
  if (file.type && file.type !== "application/pdf" && !/\.pdf$/i.test(file.name)) {{
    addMsg("bot", "Solo se aceptan archivos PDF.");
    return;
  }}
  if (file.size > CHAT_UPLOAD_MAX_MB * 1024 * 1024) {{
    addMsg("bot", `El archivo supera el límite de ${{CHAT_UPLOAD_MAX_MB}}MB.`);
    return;
  }}

  addMsg("user", "📎 " + file.name);
  const m = document.getElementById("msgs");
  const t = document.createElement("div");
  t.id = "typing"; t.className = "msg bot";
  t.innerHTML = `<div class="msg-av">{avatar_js}</div><div class="typing"><span></span><span></span><span></span></div>`;
  m.appendChild(t); m.scrollTop = m.scrollHeight;
  busy = true;
  const attachBtn = document.getElementById("attach-btn");
  if (attachBtn) attachBtn.disabled = true;

  try {{
    const formData = new FormData();
    formData.append("file", file);
    formData.append("session_id", SESSION);
    const headers = {{}};
    if (API_KEY) headers["X-API-Key"] = API_KEY;
    const res = await chatFetch(`${{API}}/api/v1/chat/${{BOT_ID}}/upload`, {{ method: "POST", headers, body: formData }});
    const data = await res.json();
    document.getElementById("typing")?.remove();
    if (!res.ok) throw new Error(data.detail || "Error al procesar el documento");
    addMsg("bot", data.message);
  }} catch(e) {{
    document.getElementById("typing")?.remove();
    addMsg("bot", "No pude procesar el documento. " + e.message);
  }} finally {{
    busy = false;
    if (attachBtn) attachBtn.disabled = false;
  }}
}}

document.getElementById("send").addEventListener("click", () => send());
document.getElementById("inp").addEventListener("keydown", e => {{
  if (e.key === "Enter" && !e.shiftKey) {{ e.preventDefault(); send(); }}
}});
document.getElementById("inp").addEventListener("input", function() {{
  this.style.height = "auto";
  this.style.height = Math.min(this.scrollHeight, 110) + "px";
}});

const attachBtnEl = document.getElementById("attach-btn");
if (attachBtnEl) {{
  const fileInput = document.getElementById("file-input");
  attachBtnEl.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {{
    if (fileInput.files[0]) uploadPdf(fileInput.files[0]);
    fileInput.value = "";
  }});
}}

const helpBtn = document.getElementById("help-btn");
if (helpBtn) {{
  const menu = document.getElementById("help-menu");
  helpBtn.addEventListener("click", e => {{ e.stopPropagation(); menu.classList.toggle("open"); }});
  document.addEventListener("click", () => menu.classList.remove("open"));
}}

function openContactForm() {{
  const menu = document.getElementById("help-menu");
  if (menu) menu.classList.remove("open");
  const form = document.getElementById("contact-form");
  if (!form) return;
  form.classList.add("open");
  document.getElementById("cf-error").classList.remove("show");
  setTimeout(() => document.getElementById("cf-name").focus(), 100);
}}

function closeContactForm() {{
  document.getElementById("contact-form")?.classList.remove("open");
}}

async function submitContactForm() {{
  const name = document.getElementById("cf-name").value.trim();
  const email = document.getElementById("cf-email").value.trim();
  const phone = document.getElementById("cf-phone").value.trim();
  const question = document.getElementById("cf-question").value.trim();
  const errorEl = document.getElementById("cf-error");
  const showError = msg => {{ errorEl.textContent = msg; errorEl.classList.add("show"); }};
  errorEl.classList.remove("show");

  if (!name) return showError("Contanos tu nombre.");
  if (!question) return showError("Contanos tu consulta.");
  if (!email && !phone) return showError("Dejanos un email o un teléfono para poder responderte.");

  const submitBtn = document.getElementById("cf-submit");
  submitBtn.disabled = true;
  submitBtn.textContent = "Enviando...";
  try {{
    const headers = {{"Content-Type": "application/json"}};
    if (API_KEY) headers["X-API-Key"] = API_KEY;
    const res = await chatFetch(`${{API}}/api/v1/chat/${{BOT_ID}}/contact-request`, {{
      method: "POST", headers,
      body: JSON.stringify({{name, email: email || null, phone: phone || null, question, session_id: SESSION}}),
    }});
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "No se pudo enviar la consulta");

    closeContactForm();
    ["cf-name", "cf-email", "cf-phone", "cf-question"].forEach(id => {{ document.getElementById(id).value = ""; }});
    addMsg("bot", data.message);
  }} catch(e) {{
    showError(e.message);
  }} finally {{
    submitBtn.disabled = false;
    submitBtn.textContent = "Enviar consulta";
  }}
}}

const BOT_FORMS = {bot_forms_js};
let currentBotForm = null;

function botFormFieldRowHtml(field) {{
  const id = `bf-f-${{field.key}}`;
  const req = field.required ? " *" : "";
  const help = field.help_text ? `<div style="font-size:11px;color:#999;margin-top:2px">${{esc(field.help_text)}}</div>` : "";
  const input = field.field_type === "file"
    ? `<input type="file" id="${{id}}" accept="application/pdf,image/jpeg,image/png">`
    : `<input type="${{field.field_type === "number" ? "number" : field.field_type === "email" ? "email" : "text"}}" id="${{id}}" maxlength="1000">`;
  return `<label for="${{id}}">${{esc(field.label)}}${{req}}</label>${{input}}${{help}}`;
}}

function openBotForm(formId) {{
  const form = BOT_FORMS.find(f => f.id === formId);
  if (!form) return;
  document.getElementById("help-menu")?.classList.remove("open");
  currentBotForm = form;
  document.getElementById("bf-title").textContent = form.title;
  const desc = document.getElementById("bf-description");
  desc.textContent = form.description || "";
  desc.style.display = form.description ? "" : "none";
  document.getElementById("bf-fields").innerHTML = form.fields.map(botFormFieldRowHtml).join("");
  document.getElementById("bot-form")?.classList.add("open");
  document.getElementById("bf-error").classList.remove("show");
  setTimeout(() => document.getElementById("bf-fields").querySelector("input")?.focus(), 100);
}}

function closeBotForm() {{
  document.getElementById("bot-form")?.classList.remove("open");
}}

async function submitBotForm() {{
  if (!currentBotForm) return;
  const errorEl = document.getElementById("bf-error");
  const showError = msg => {{ errorEl.textContent = msg; errorEl.classList.add("show"); }};
  errorEl.classList.remove("show");

  const fd = new FormData();
  fd.append("session_id", SESSION);
  for (const field of currentBotForm.fields) {{
    const el = document.getElementById(`bf-f-${{field.key}}`);
    if (field.field_type === "file") {{
      const file = el?.files?.[0];
      if (!file) {{ if (field.required) return showError(`Falta adjuntar: ${{field.label}}`); continue; }}
      fd.append(`file_${{field.key}}`, file);
    }} else {{
      const value = (el?.value || "").trim();
      if (!value) {{ if (field.required) return showError(`Falta completar: ${{field.label}}`); continue; }}
      fd.append(`field_${{field.key}}`, value);
    }}
  }}

  const submitBtn = document.getElementById("bf-submit");
  submitBtn.disabled = true;
  submitBtn.textContent = "Enviando...";
  try {{
    const headers = {{}};
    if (API_KEY) headers["X-API-Key"] = API_KEY;
    const res = await chatFetch(`${{API}}/api/v1/chat/${{BOT_ID}}/forms/${{currentBotForm.id}}/submit`, {{
      method: "POST", headers, body: fd,
    }});
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "No se pudo enviar el formulario");
    closeBotForm();
    addMsg("bot", data.message);
  }} catch(e) {{
    showError(e.message);
  }} finally {{
    submitBtn.disabled = false;
    submitBtn.textContent = "Enviar";
  }}
}}

document.getElementById("cf-close")?.addEventListener("click", closeContactForm);
document.getElementById("cf-submit")?.addEventListener("click", submitContactForm);
document.querySelector("#help-menu .contact-form-btn")?.addEventListener("click", openContactForm);
document.getElementById("help-menu")?.addEventListener("click", e => {{
  const btn = e.target.closest(".bot-form-btn");
  if (btn) openBotForm(btn.dataset.formId);
}});
document.getElementById("bf-close")?.addEventListener("click", closeBotForm);
document.getElementById("bf-submit")?.addEventListener("click", submitBotForm);
// El chip "Formulario" (inline, tras una respuesta sin resultado) se arma dinámicamente en
// addMsg(): se delega el click en #msgs en vez de bindear cada chip al insertarlo.
document.getElementById("msgs").addEventListener("click", e => {{
  if (e.target.closest(".contact-form-btn")) openContactForm();
}});
</script>
</body>
</html>"""


def _tint_hex(hex_color: str, amount: float = 0.85) -> str:
    """Mezcla un color hex con blanco (amount=1 -> blanco puro) para un tono pastel
    siempre legible con texto oscuro, sin importar cuán saturado sea el color original."""
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return "#f5f5f8"
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return "#f5f5f8"
    mix = lambda c: round(c + (255 - c) * amount)
    return f"#{mix(r):02x}{mix(g):02x}{mix(b):02x}"


def _public_api_url(request: Request, configured: Optional[str] = None) -> str:
    """URL base del API para el navegador: la del bot (widget_config.api_url), si no
    PUBLIC_API_URL, y como último recurso el origen de la request (nunca un localhost fijo)."""
    url = configured or settings.PUBLIC_API_URL or str(request.base_url)
    return url.rstrip("/")


def _avatar_html(avatar_value: str, api_url: str) -> str:
    """HTML seguro para el avatar: <img> si es una URL/path de imagen subida, o el
    emoji/texto escapado si no. Nunca vuelca el valor crudo sin escapar."""
    if avatar_value.startswith(("http://", "https://")):
        src = avatar_value
    elif avatar_value.startswith("/"):
        src = api_url.rstrip("/") + avatar_value
    else:
        return html.escape(avatar_value)
    return f'<img src="{html.escape(src)}" style="width:100%;height:100%;border-radius:50%;object-fit:cover;display:block">'


@chat_router.get("/{bot_id}", response_class=HTMLResponse)
async def chat_page(bot_id: str, request: Request, key: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    """Sirve la página HTML del chat — usada por iframe y 'Abrir en nueva pestaña'."""
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Bot no encontrado o inactivo")

    config = bot.widget_config or {}
    primary_color = config.get("primary_color", "#6c63ff")
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", primary_color or ""):
        primary_color = "#6c63ff"  # valor libre en config solo se usa dentro de <style>; validar como color
    secondary_color = config.get("secondary_color", "#a78bfa")
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", secondary_color or ""):
        secondary_color = "#a78bfa"
    bot_bubble_color = _tint_hex(secondary_color, 0.85)
    avatar = bot.bot_avatar_url or "🤖"
    api_url = _public_api_url(request, config.get("api_url"))
    avatar_html = _avatar_html(avatar, api_url)
    gov_logo_url = _gov_logo_url()
    gov_logo_html = (
        f'<img class="gov-logo" src="{html.escape(api_url.rstrip("/") + gov_logo_url)}" alt="Gobierno de Salta">'
        if gov_logo_url else ""
    )
    def _human_contact_menu(bot, id_prefix: str, extra_items: list = None) -> tuple[str, str, str]:
        """Botón + menú desplegable + panel del formulario de intervención humana. extra_items
        son botones adicionales para el mismo menú (los formularios del bot): el botón/menú se
        arman igual aunque el bot no tenga contacto configurado, si hay al menos un extra_item.
        HTML vacío (los tres) si no hay ni contacto ni formularios. Reutilizado por la página de
        chat completa; el widget (JS aparte) arma el suyo con la misma info vía config."""
        has_contact = bool(bot.contact_email or bot.contact_whatsapp)
        extra_items = extra_items or []
        if not has_contact and not extra_items:
            return "", "", ""

        items = []
        if has_contact:
            items.append('<button type="button" class="contact-form-btn">📝 Completar formulario</button>')
            if bot.contact_whatsapp:
                wa = f"https://wa.me/{html.escape(bot.contact_whatsapp)}"
                items.append(f'<a href="{wa}" target="_blank" rel="noopener">🟢 Escribir por WhatsApp</a>')
        items += extra_items
        button = f'<button type="button" id="{id_prefix}-btn" aria-label="Más opciones" title="Más opciones">🆘</button>'
        menu = f'<div id="{id_prefix}-menu">' + "".join(items) + "</div>"

        if not has_contact:
            return button, menu, ""

        wa_link = (
            f'<a class="cf-wa" href="https://wa.me/{html.escape(bot.contact_whatsapp)}" target="_blank" rel="noopener">'
            '🟢 O escribinos directo por WhatsApp</a>'
            if bot.contact_whatsapp else ""
        )
        form = f'''<div id="contact-form">
  <div class="cf-header"><span>Hablar con una persona</span><button type="button" id="cf-close" aria-label="Cerrar">✕</button></div>
  <div class="cf-body">
    <label for="cf-name">Nombre</label>
    <input type="text" id="cf-name" maxlength="200">
    <label for="cf-email">Email</label>
    <input type="email" id="cf-email">
    <label for="cf-phone">Teléfono</label>
    <input type="tel" id="cf-phone" placeholder="Con código de país, ej: 5493871234567">
    <label for="cf-question">Tu consulta</label>
    <textarea id="cf-question" rows="4" maxlength="2000"></textarea>
    <div class="cf-hint">Dejanos un email o un teléfono para poder responderte.</div>
    <div class="cf-error" id="cf-error"></div>
    <button type="button" class="cf-submit" id="cf-submit">Enviar consulta</button>
    {wa_link}
  </div>
</div>'''
        return button, menu, form

    bot_forms = await _active_bot_forms_json(bot_id, db)
    form_menu_items = [
        f'<button type="button" class="bot-form-btn" data-form-id="{html.escape(f["id"])}">📋 {html.escape(f["title"])}</button>'
        for f in bot_forms
    ]
    help_button_html, help_menu_html, contact_form_html = _human_contact_menu(bot, "help", form_menu_items)
    # Panel genérico (igual para cualquier formulario): el contenido lo arma el JS según el
    # esquema de BOT_FORMS al abrirlo — evita repetir un <div> por formulario en el HTML.
    bot_form_html = ('''<div id="bot-form">
  <div class="cf-header"><span id="bf-title">Formulario</span><button type="button" id="bf-close" aria-label="Cerrar">✕</button></div>
  <div class="cf-body">
    <div id="bf-description" style="font-size:12.5px;color:#666;margin-bottom:10px"></div>
    <div id="bf-fields"></div>
    <div class="cf-error" id="bf-error"></div>
    <button type="button" class="cf-submit" id="bf-submit">Enviar</button>
  </div>
</div>''') if bot_forms else ""

    attach_button_html = (
        '<input type="file" id="file-input" accept="application/pdf" style="display:none">'
        '<button type="button" id="attach-btn" aria-label="Adjuntar PDF" title="Adjuntar PDF">📎</button>'
        if bot.allow_user_uploads else ""
    )

    footer_logo_url = _footer_logo_url()
    footer_logo_html = (
        f'<div class="footer-logo"><img src="{html.escape(api_url.rstrip("/") + footer_logo_url)}" alt="Modernización"></div>'
        if footer_logo_url else ""
    )
    org_logo_html = ""
    if bot.org_logo_url:
        org_src = bot.org_logo_url
        if org_src.startswith("/"):
            org_src = api_url.rstrip("/") + org_src
        org_logo_html = f'<img class="org-logo" src="{html.escape(org_src)}" alt="Logo del organismo">'

    def js_str(value: str) -> str:
        # Literal JS seguro (comillas incluidas): escapa comillas/backslashes y evita </script>
        return json.dumps(value).replace("</", "<\\/")

    page_html = CHAT_PAGE_TEMPLATE.format(
        bot_id=bot_id,
        bot_id_js=js_str(bot_id),
        bot_name=html.escape(bot.bot_name or bot.name),
        welcome_message_js=js_str(bot.welcome_message or "¡Hola! ¿En qué puedo ayudarte?"),
        primary_color=primary_color,
        secondary_color=secondary_color,
        bot_bubble_color=bot_bubble_color,
        avatar=avatar_html,  # ya es HTML seguro (img escapado o texto escapado), no volver a escapar
        gov_logo_html=gov_logo_html,
        footer_logo_html=footer_logo_html,
        org_logo_html=org_logo_html,
        avatar_js=js_str(avatar_html)[1:-1],  # sin comillas: se inserta dentro de un template literal ya entrecomillado
        api_url_js=js_str(api_url),
        api_key_js=js_str(key) if key else "null",
        require_login_js="true" if bot.require_login else "false",
        suggested_questions_js=json.dumps(bot.suggested_questions or []).replace("</", "<\/"),
        help_button_html=help_button_html,
        help_menu_html=help_menu_html,
        contact_form_html=contact_form_html,
        bot_form_html=bot_form_html,
        bot_forms_js=json.dumps(bot_forms).replace("</", "<\/"),
        contact_email_js=js_str(bot.contact_email or ""),
        contact_whatsapp_js=js_str(bot.contact_whatsapp or ""),
        bot_name_js=js_str(bot.bot_name or bot.name),
        attach_button_html=attach_button_html,
        chat_upload_max_mb_js=str(settings.CHAT_UPLOAD_MAX_SIZE_MB),
    )
    return HTMLResponse(content=page_html)


async def _authorize_public_chat(bot_id: str, request: Request, db: AsyncSession) -> Optional[ChatUser]:
    """Control de acceso del chat público. Devuelve el usuario del chat (bots con login) o None.

    1) API keys: si el bot tiene keys activas, exige una válida en X-API-Key.
    2) Login: si el bot tiene require_login, exige un token de sesión válido de ESE bot
       (Authorization: Bearer ...); sin él, 401.
    Un bot sin keys ni login queda abierto como siempre — los ya embebidos no se rompen."""
    await _check_api_key(bot_id, request, db)
    bot = await db.get(Chatbot, bot_id)
    if bot is None or not bot.require_login:
        return None
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    user = await chat_login.user_from_token(db, token, bot_id)
    if user is None:
        raise HTTPException(401, "Iniciá sesión para usar este chat", headers={"WWW-Authenticate": 'Bearer realm="chat"'})
    return user


async def _check_api_key(bot_id: str, request: Request, db: AsyncSession) -> None:
    """Si el bot tiene API keys activas configuradas, exige una válida en X-API-Key (y su
    allowed_origins si tiene alguno definido). Si no tiene ninguna key activa, no exige nada."""
    result = await db.execute(select(APIKey).where(APIKey.chatbot_id == bot_id, APIKey.is_active == True))
    keys = result.scalars().all()
    if not keys:
        return

    provided = request.headers.get("x-api-key")
    if not provided:
        raise HTTPException(401, "Este chatbot requiere una API key (header X-API-Key)")

    provided_hash = _hash_api_key(provided)
    matched = next((k for k in keys if k.key_hash == provided_hash), None)
    if not matched:
        raise HTTPException(401, "API key inválida")

    if matched.allowed_origins:
        origin = request.headers.get("origin")
        if not origin or origin not in matched.allowed_origins:
            raise HTTPException(403, "Origen no permitido para esta API key")

    matched.last_used = datetime.now(timezone.utc)
    matched.requests_count = (matched.requests_count or 0) + 1
    await db.commit()


@chat_router.post("/{bot_id}")
async def chat_api(
    bot_id: str,
    data: ChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Endpoint POST de la API de chat."""
    chat_user = await _authorize_public_chat(bot_id, request, db)
    svc = ChatService(db)
    try:
        result = await svc.chat(
            chatbot_id=bot_id,
            session_id=data.session_id,
            user_message=data.message,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            chat_user_id=chat_user.id if chat_user else None,
            page_path=data.page_path,
        )
        return result
    except BotUnavailable as e:
        # Sin key propia o sin cupo: el usuario final ve un mensaje genérico; el motivo real queda en el log
        logger.warning("bot_unavailable", bot_id=bot_id, reason=str(e))
        if e.public_message == MSG_UNAVAILABLE:  # el aviso del límite ya lo maneja record_usage (80%/100%)
            asyncio.create_task(notify_bot_event(bot_id, "no-api-key", f"Bot {bot_id} sin API key propia", str(e)))
        raise HTTPException(503, e.public_message)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error("chat_error", error=scrub_secrets(str(e)))
        asyncio.create_task(notify_bot_failure(bot_id, e))
        raise HTTPException(500, "Error interno del servidor")


@chat_router.post("/{bot_id}/upload")
async def chat_upload_pdf(
    bot_id: str,
    request: Request,
    session_id: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Sube un PDF desde el chat público para analizarlo en ESA conversación puntual (no se
    indexa en la base de conocimiento del bot; una subida nueva reemplaza a la anterior).
    Requiere que el bot tenga allow_user_uploads activado desde el admin."""
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Chatbot no disponible")
    if not bot.allow_user_uploads:
        raise HTTPException(403, "Este bot no tiene habilitada la subida de documentos")
    chat_user = await _authorize_public_chat(bot_id, request, db)

    content = await file.read()
    if len(content) > settings.chat_upload_max_size_bytes:
        raise HTTPException(413, f"El archivo supera el límite de {settings.CHAT_UPLOAD_MAX_SIZE_MB}MB")
    if not content:
        raise HTTPException(400, "El archivo está vacío")
    # Se valida la firma real del archivo (no el content-type que declara el navegador, que
    # puede venir mal seteado según el SO/navegador) — mismo criterio que _sniff_image_ext.
    if not content.startswith(b"%PDF-"):
        raise HTTPException(400, "Solo se aceptan archivos PDF")

    # Se extrae en un temporal que se borra apenas termina — no se guarda en disco ni se indexa,
    # solo su texto (acotado) queda en la conversación (Conversation.uploaded_doc_text).
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        pages = await DocumentExtractor.extract(tmp_path, "application/pdf")
    except Exception as e:
        logger.error("chat_upload_extract_error", bot_id=bot_id, error=scrub_secrets(str(e)))
        raise HTTPException(400, "No se pudo leer el PDF (¿está dañado o protegido?)")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

    if not pages:
        raise HTTPException(400, "No se pudo extraer texto del PDF (puede ser una imagen escaneada sin OCR disponible)")

    truncated_pages = pages[: settings.CHAT_UPLOAD_MAX_PAGES]
    full_text = "\n\n".join(f"[Página {p['page']}]\n{p['text']}" for p in truncated_pages)
    char_truncated = len(full_text) > settings.CHAT_UPLOAD_MAX_CHARS
    text = full_text[: settings.CHAT_UPLOAD_MAX_CHARS]
    page_truncated = len(pages) > len(truncated_pages)

    safe_name = _safe_filename(file.filename or "documento.pdf")
    svc = ChatService(db)
    await svc.attach_uploaded_document(
        chatbot_id=bot_id,
        session_id=session_id,
        filename=safe_name,
        text=text,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        chat_user_id=chat_user.id if chat_user else None,
    )

    notice = ""
    if page_truncated:
        notice = f" (se analizaron las primeras {len(truncated_pages)} de {len(pages)} páginas)"
    elif char_truncated:
        notice = " (documento largo: se analizó un extracto)"
    message = f"📄 Documento «{safe_name}» cargado{notice}. Preguntame lo que quieras sobre su contenido."

    logger.info("chat_upload_ok", bot_id=bot_id, filename=safe_name, pages=len(pages), chars=len(text))
    return {
        "filename": safe_name,
        "pages": len(pages),
        "truncated": page_truncated or char_truncated,
        "message": message,
    }


@chat_router.post("/{bot_id}/contact-request")
async def submit_contact_request(
    bot_id: str,
    data: ContactRequestCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Formulario 'hablar con una persona' del chat público: guarda el pedido (se ve desde el
    dashboard, por bot y global para superadmin) y avisa por mail a bot.contact_email —
    best-effort, el pedido queda guardado aunque el envío falle."""
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Chatbot no disponible")
    if not bot.contact_email and not bot.contact_whatsapp:
        raise HTTPException(403, "Este bot no tiene habilitado el contacto con una persona")
    chat_user = await _authorize_public_chat(bot_id, request, db)

    conversation_id = None
    if data.session_id:
        stmt = (select(Conversation)
                .where(Conversation.chatbot_id == bot_id, Conversation.session_id == data.session_id,
                       Conversation.is_active == True)
                .order_by(Conversation.started_at.desc()))
        if chat_user:  # solo sus propias conversaciones: otro usuario no puede colgarse de un session_id ajeno
            stmt = stmt.where(Conversation.chat_user_id == chat_user.id)
        conv = await db.scalar(stmt)
        conversation_id = conv.id if conv else None

    req = HumanContactRequest(
        chatbot_id=bot_id,
        conversation_id=conversation_id,
        name=data.name,
        email=data.email,
        phone=data.phone,
        question=data.question,
        ip_address=get_client_ip(request),
    )
    db.add(req)
    await db.commit()
    await db.refresh(req)

    email_sent = False
    if bot.contact_email:
        email_sent = await send_human_contact_email(
            to_email=bot.contact_email, bot_name=bot.bot_name or bot.name,
            name=data.name, email=data.email or "", phone=data.phone or "", question=data.question,
        )
        if email_sent:
            req.email_sent = True
            await db.commit()

    logger.info("contact_request_created", bot_id=bot_id, request_id=req.id, email_sent=email_sent)
    return {"ok": True, "message": "¡Gracias! Recibimos tu consulta y te vamos a contactar a la brevedad."}


@chat_router.post("/{bot_id}/forms/{form_id}/submit")
async def submit_bot_form(bot_id: str, form_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Envío de un formulario del bot desde el chat público. Los campos vienen en multipart con
    nombre dinámico (field_<key> para texto/número/email, file_<key> para archivo) porque el
    esquema lo arma el admin — no hay forma de tiparlos como parámetros fijos de FastAPI."""
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Chatbot no disponible")
    chat_user = await _authorize_public_chat(bot_id, request, db)

    form = await db.get(BotForm, form_id, options=[selectinload(BotForm.fields)])
    if not form or form.chatbot_id != bot_id or not form.is_active:
        raise HTTPException(404, "Formulario no disponible")

    try:
        form_data = await request.form()
    except Exception:
        raise HTTPException(400, "No se pudo leer el formulario enviado")
    session_id = form_data.get("session_id")
    session_id = session_id.strip() if isinstance(session_id, str) and session_id.strip() else None

    data: dict = {}
    to_save: list = []  # (field, UploadFile, content, mime, ext)
    errors: list = []
    for field in form.fields:
        if field.field_type == FormFieldType.file:
            upload = form_data.get(f"file_{field.key}")
            # request.form() devuelve starlette.datastructures.UploadFile, la clase BASE de la
            # que hereda fastapi.UploadFile — isinstance contra la de fastapi acá da falso siempre.
            if not isinstance(upload, StarletteUploadFile) or not upload.filename:
                if field.required:
                    errors.append(f"Falta adjuntar: {field.label}")
                continue
            content = await upload.read()
            if not content:
                if field.required:
                    errors.append(f"Falta adjuntar: {field.label}")
                continue
            if len(content) > settings.form_file_max_size_bytes:
                errors.append(f"{field.label}: el archivo supera el límite de {settings.FORM_FILE_MAX_SIZE_MB}MB")
                continue
            sniffed = _sniff_form_file(content)
            if not sniffed:
                errors.append(f"{field.label}: solo se aceptan PDF, JPG o PNG")
                continue
            mime, ext = sniffed
            to_save.append((field, upload, content, mime, ext))
            continue

        raw = form_data.get(f"field_{field.key}")
        value = raw.strip() if isinstance(raw, str) else ""
        if not value:
            if field.required:
                errors.append(f"Falta completar: {field.label}")
            continue
        if len(value) > 1000:
            errors.append(f"{field.label}: texto demasiado largo (máx 1000 caracteres)")
            continue
        if field.field_type == FormFieldType.number:
            try:
                float(value.replace(",", "."))
            except ValueError:
                errors.append(f"{field.label}: tiene que ser un número")
                continue
        elif field.field_type == FormFieldType.email:
            if not EMAIL_FIELD_RE.match(value):
                errors.append(f"{field.label}: el email no es válido")
                continue
        data[field.key] = value

    if errors:
        raise HTTPException(400, " · ".join(errors))

    conversation_id = None
    if session_id:
        stmt = (select(Conversation)
                .where(Conversation.chatbot_id == bot_id, Conversation.session_id == session_id,
                       Conversation.is_active == True)
                .order_by(Conversation.started_at.desc()))
        if chat_user:
            stmt = stmt.where(Conversation.chat_user_id == chat_user.id)
        conv = await db.scalar(stmt)
        conversation_id = conv.id if conv else None

    submission = BotFormSubmission(
        form_id=form_id, chatbot_id=bot_id, conversation_id=conversation_id,
        data=data, ip_address=get_client_ip(request),
    )
    db.add(submission)
    await db.flush()  # necesita el id de la respuesta para la carpeta de archivos

    if to_save:
        form_dir = os.path.join(FORM_FILES_DIR, bot_id, submission.id)
        os.makedirs(form_dir, exist_ok=True)
        for field, upload, content, mime, ext in to_save:
            safe_name = f"{uuid.uuid4()}{ext}"
            async with aiofiles.open(os.path.join(form_dir, safe_name), "wb") as fh:
                await fh.write(content)
            db.add(BotFormSubmissionFile(
                submission_id=submission.id, field_key=field.key, filename=safe_name,
                original_filename=_safe_filename(upload.filename), mime_type=mime, file_size=len(content),
            ))

    await db.commit()
    logger.info("bot_form_submitted", bot_id=bot_id, form_id=form_id, submission_id=submission.id, files=len(to_save))
    return {"ok": True, "message": form.success_message or "¡Gracias! Recibimos tu información."}


# ═══════════════════════════════════════════════════════════════
# CONTACT REQUESTS — formulario "hablar con una persona": lectura/gestión desde el dashboard
# ═══════════════════════════════════════════════════════════════

contact_requests_router = APIRouter(prefix="/chatbots/{bot_id}/contact-requests", tags=["contact-requests"])


def _serialize_contact_request(r: HumanContactRequest, include_bot_name: bool = False) -> dict:
    out = {
        "id": r.id, "chatbot_id": r.chatbot_id, "conversation_id": r.conversation_id,
        "name": r.name, "email": r.email, "phone": r.phone, "question": r.question,
        "status": r.status.value, "email_sent": r.email_sent,
        "created_at": r.created_at.isoformat(),
        "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        "resolved_by": r.resolved_by,
        "resolved_by_username": r.resolver.username if r.resolver else None,
    }
    if include_bot_name:
        out["chatbot_name"] = r.chatbot.name if r.chatbot else None
    return out


@contact_requests_router.get("/")
async def list_contact_requests(bot_id: str, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(HumanContactRequest).where(HumanContactRequest.chatbot_id == bot_id)
        .options(selectinload(HumanContactRequest.resolver))
        .order_by(HumanContactRequest.created_at.desc())
    )
    return [_serialize_contact_request(r) for r in result.scalars().all()]


class ContactRequestUpdate(BaseModel):
    status: ContactRequestStatus


@contact_requests_router.patch("/{request_id}")
async def update_contact_request(
    bot_id: str, request_id: str, data: ContactRequestUpdate,
    payload: dict = Depends(require_role("operator")), db: AsyncSession = Depends(get_db),
):
    await _get_owned_chatbot(bot_id, payload, db)
    req = await db.get(HumanContactRequest, request_id)
    if not req or req.chatbot_id != bot_id:
        raise HTTPException(404, "Consulta no encontrada")
    req.status = data.status
    if data.status == ContactRequestStatus.resolved:
        req.resolved_by = payload["sub"]
        req.resolved_at = datetime.now(timezone.utc)
    else:
        # Se reabre: resolved_by/resolved_at reflejan la resolución VIGENTE, no un historial.
        req.resolved_by = None
        req.resolved_at = None
    await db.commit()
    return {"ok": True}


admin_contact_router = APIRouter(prefix="/admin/contact-requests", tags=["contact-requests"])


@admin_contact_router.get("/")
async def list_all_contact_requests(
    status: Optional[ContactRequestStatus] = None,
    payload: dict = Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db),
):
    """Vista global para superadmin: consultas de TODOS los bots."""
    query = (
        select(HumanContactRequest)
        .options(selectinload(HumanContactRequest.chatbot), selectinload(HumanContactRequest.resolver))
        .order_by(HumanContactRequest.created_at.desc())
    )
    if status:
        query = query.where(HumanContactRequest.status == status)
    result = await db.execute(query)
    return [_serialize_contact_request(r, include_bot_name=True) for r in result.scalars().all()]


# ═══════════════════════════════════════════════════════════════
# ANALYTICS
# ═══════════════════════════════════════════════════════════════

analytics_router = APIRouter(prefix="/analytics", tags=["analytics"])


@analytics_router.get("/dashboard")
async def dashboard_stats(payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    # Superadmin: totales globales. El resto: solo los bots que puede ver (dueño o asignado).
    visible = _visible_bot_ids(payload)

    def scoped(query, bot_id_col):
        return query if visible is None else query.where(bot_id_col.in_(visible))

    bots_count = await db.scalar(scoped(select(func.count(Chatbot.id)), Chatbot.id))
    docs_count = await db.scalar(scoped(
        select(func.count(Document.id)).where(Document.status == DocumentStatus.ready), Document.chatbot_id))
    convs_count = await db.scalar(scoped(select(func.count(Conversation.id)), Conversation.chatbot_id))
    msgs_count = await db.scalar(scoped(
        select(func.count(Message.id)).join(Conversation, Message.conversation_id == Conversation.id),
        Conversation.chatbot_id))
    mes = current_month()
    t = (await db.execute(scoped(select(
        func.coalesce(func.sum(Chatbot.total_tokens_used), 0),
        func.coalesce(func.sum(Chatbot.total_prompt_tokens), 0),
        func.coalesce(func.sum(Chatbot.total_completion_tokens), 0),
        func.coalesce(func.sum(Chatbot.total_embedding_tokens), 0),
        func.coalesce(func.sum(Chatbot.total_cost_usd), 0),
        func.coalesce(func.sum(case((Chatbot.usage_month == mes, Chatbot.usage_month_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((Chatbot.usage_month == mes, Chatbot.usage_month_cost_usd), else_=0)), 0),
    ), Chatbot.id))).one()
    return {"chatbots": bots_count, "documents_ready": docs_count,
            "conversations": convs_count, "messages": msgs_count,
            "total_tokens_used": int(t[0]),
            "total_prompt_tokens": int(t[1]), "total_completion_tokens": int(t[2]),
            "total_embedding_tokens": int(t[3]), "total_cost_usd": float(t[4]),
            "usage_month": mes, "month_tokens": int(t[5]), "month_cost_usd": float(t[6])}


@analytics_router.get("/bot-usage/{bot_id}")
async def bot_usage(bot_id: str, days: int = 30, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    """Desglose del consumo de un bot. Los mensajes explican el consumo de las conversaciones (por modelo y
    por día); la diferencia contra los totales del bot es el embedding de la ingesta de documentos."""
    bot = await _get_owned_chatbot(bot_id, payload, db)
    days = max(1, min(days, 365))
    from datetime import timedelta
    since = datetime.now(timezone.utc) - timedelta(days=days)
    sums = (
        func.count(Message.id), func.coalesce(func.sum(Message.prompt_tokens), 0),
        func.coalesce(func.sum(Message.completion_tokens), 0), func.coalesce(func.sum(Message.embedding_tokens), 0),
        func.coalesce(func.sum(Message.total_tokens), 0), func.coalesce(func.sum(Message.cost_usd), 0),
        func.count(Message.id).filter(Message.cost_usd.is_(None)),
        func.coalesce(func.sum(Message.web_searches), 0),
    )
    def row(r):
        return {"messages": r[0], "prompt_tokens": int(r[1]), "completion_tokens": int(r[2]),
                "embedding_tokens": int(r[3]), "total_tokens": int(r[4]), "cost_usd": float(r[5]),
                "unpriced_messages": r[6], "web_searches": int(r[7])}

    attributed = (await db.execute(select(*sums).select_from(Message).join(
        Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.chatbot_id == bot_id, Message.role == MessageRole.assistant))).one()
    by_model = (await db.execute(select(Message.provider_used, Message.model_used, *sums)
        .select_from(Message).join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.chatbot_id == bot_id, Message.role == MessageRole.assistant)
        .group_by(Message.provider_used, Message.model_used)
        .order_by(func.sum(Message.total_tokens).desc()))).all()
    daily = (await db.execute(select(func.date(Message.created_at), *sums)
        .select_from(Message).join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.chatbot_id == bot_id, Message.role == MessageRole.assistant, Message.created_at >= since)
        .group_by(func.date(Message.created_at)).order_by(func.date(Message.created_at)))).all()

    attributed_d = row(attributed)
    return {
        "totals": {
            "tokens": bot.total_tokens_used or 0,
            "prompt_tokens": bot.total_prompt_tokens or 0,
            "completion_tokens": bot.total_completion_tokens or 0,
            "embedding_tokens": bot.total_embedding_tokens or 0,
            "web_searches": bot.total_web_searches or 0,
            "cost_usd": float(bot.total_cost_usd or 0),
        },
        "conversations_attributed": attributed_d,
        "ingestion_embedding_tokens": max(0, (bot.total_embedding_tokens or 0) - attributed_d["embedding_tokens"]),
        "by_model": [{"provider": r[0], "model": r[1], **row(r[2:])} for r in by_model],
        "daily": [{"date": r[0].isoformat(), **row(r[1:])} for r in daily],
        "days": days,
    }


@analytics_router.get("/conversations")
async def list_conversations(bot_id: Optional[str] = None,
                             page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                             payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    """Conversaciones de todos los bots visibles para el usuario (o de uno solo), paginadas."""
    filters = []
    if bot_id:
        await _get_owned_chatbot(bot_id, payload, db)
        filters.append(Conversation.chatbot_id == bot_id)
    else:
        visible = _visible_bot_ids(payload)
        if visible is not None:
            filters.append(Conversation.chatbot_id.in_(visible))
    total = await db.scalar(select(func.count(Conversation.id)).where(*filters)) or 0
    rows = (await db.execute(
        select(Conversation, Chatbot.name, ChatUser.username)
        .join(Chatbot, Chatbot.id == Conversation.chatbot_id)
        .outerjoin(ChatUser, ChatUser.id == Conversation.chat_user_id)
        .where(*filters)
        # El id desempata: sin él, dos inicios iguales podrían repetirse o saltearse entre páginas
        .order_by(Conversation.started_at.desc(), Conversation.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [{"id": c.id, "chatbot_id": c.chatbot_id, "chatbot_name": name,
                       "session_id": c.session_id, "chat_user": chat_username,
                       "total_messages": c.total_messages, "total_tokens": c.total_tokens,
                       "started_at": c.started_at.isoformat(),
                       "last_activity": c.last_activity.isoformat()} for c, name, chat_username in rows]}


MAX_EXPORT_CONVERSATIONS = 5000


class ConversationExport(BaseModel):
    ids: Optional[List[str]] = None      # exportar solo estas
    all: bool = False                    # o todas las del filtro (bot_id) ...
    bot_id: Optional[str] = None
    exclude_ids: Optional[List[str]] = None  # ... menos estas


@analytics_router.post("/conversations/export")
async def export_conversations(data: ConversationExport, payload: dict = Depends(require_role("viewer")),
                               db: AsyncSession = Depends(get_db)):
    """Excel con las conversaciones elegidas y todos sus mensajes. Solo incluye bots visibles
    para el usuario: un id de un bot ajeno simplemente no aparece en el archivo."""
    from app.services.conversation_export import build_xlsx, transcript
    if not data.all and not data.ids:
        raise HTTPException(400, "No hay conversaciones seleccionadas")
    filters = []
    if data.bot_id:
        await _get_owned_chatbot(data.bot_id, payload, db)
        filters.append(Conversation.chatbot_id == data.bot_id)
    else:
        visible = _visible_bot_ids(payload)
        if visible is not None:
            filters.append(Conversation.chatbot_id.in_(visible))
    if data.all:
        if data.exclude_ids:
            filters.append(Conversation.id.notin_(data.exclude_ids))
    else:
        if len(data.ids) > MAX_EXPORT_CONVERSATIONS:
            raise HTTPException(413, f"Se pueden exportar hasta {MAX_EXPORT_CONVERSATIONS} conversaciones por vez")
        filters.append(Conversation.id.in_(data.ids))
    total = await db.scalar(select(func.count(Conversation.id)).where(*filters)) or 0
    if total == 0:
        raise HTTPException(404, "No hay conversaciones para exportar")
    if total > MAX_EXPORT_CONVERSATIONS:
        raise HTTPException(413, f"Son {total} conversaciones; el máximo por archivo es {MAX_EXPORT_CONVERSATIONS}. "
                                 "Filtrá por bot o seleccioná menos.")
    rows = (await db.execute(
        select(Conversation, Chatbot.name, ChatUser.username)
        .join(Chatbot, Chatbot.id == Conversation.chatbot_id)
        .outerjoin(ChatUser, ChatUser.id == Conversation.chat_user_id)
        .where(*filters).order_by(Conversation.started_at.desc(), Conversation.id.desc())
    )).all()
    convs = [{"bot": name, "id": c.id, "session_id": c.session_id, "chat_user": chat_username or "",
              "ip": valid_ip(c.ip_address) or "No registrada",
              "started_at": c.started_at, "last_activity": c.last_activity,
              "total_messages": c.total_messages, "total_tokens": c.total_tokens, "chat": ""}
             for c, name, chat_username in rows]
    bot_of = {c["id"]: c["bot"] for c in convs}
    conv_by_id = {c["id"]: c for c in convs}
    order = {c["id"]: i for i, c in enumerate(convs)}
    ids = list(bot_of)
    msgs = []
    for i in range(0, len(ids), 500):
        part = (await db.execute(
            select(Message).where(Message.conversation_id.in_(ids[i:i + 500]))
            .order_by(Message.conversation_id, Message.created_at))).scalars().all()
        msgs.extend({"bot": bot_of[m.conversation_id], "conversation_id": m.conversation_id,
                     "created_at": m.created_at, "role": m.role.value, "content": m.content,
                     "ip": conv_by_id[m.conversation_id]["ip"],
                     "chat_user": conv_by_id[m.conversation_id]["chat_user"],
                     "model_used": m.model_used, "total_tokens": m.total_tokens,
                     "cost_usd": m.cost_usd, "latency_ms": m.latency_ms} for m in part)
    # Mismo orden que la hoja de conversaciones (más recientes primero); dentro de cada una, cronológico
    msgs.sort(key=lambda m: order[m["conversation_id"]])
    by_conv = {}
    for m in msgs:
        by_conv.setdefault(m["conversation_id"], []).append(m)
    for c in convs:
        c["chat"] = transcript(by_conv.get(c["id"], []))
    content = await asyncio.to_thread(build_xlsx, convs, msgs)
    logger.info("conversations_exported", user=payload["sub"], conversations=len(convs), messages=len(msgs))
    filename = f"conversaciones_{datetime.now(timezone.utc):%Y%m%d_%H%M}.xlsx"
    return Response(content=content,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@analytics_router.get("/conversations/{bot_id}")
async def bot_conversations(bot_id: str, limit: int = 50, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    result = await db.execute(
        select(Conversation).where(Conversation.chatbot_id == bot_id)
        .order_by(Conversation.started_at.desc()).limit(limit)
    )
    convs = result.scalars().all()
    return [{"id": c.id, "session_id": c.session_id,
             "total_messages": c.total_messages, "total_tokens": c.total_tokens,
             "started_at": c.started_at.isoformat(),
             "last_activity": c.last_activity.isoformat()} for c in convs]


@analytics_router.get("/conversations/{conv_id}/messages")
async def conversation_messages(conv_id: str, payload: dict = Depends(require_role("viewer")), db: AsyncSession = Depends(get_db)):
    conv = await db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404, "Conversación no encontrada")
    await _get_owned_chatbot(conv.chatbot_id, payload, db)
    result = await db.execute(
        select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at)
    )
    msgs = result.scalars().all()
    return [{"id": m.id, "role": m.role.value, "content": m.content,
             "model_used": m.model_used, "total_tokens": m.total_tokens,
             "embedding_tokens": m.embedding_tokens, "cost_usd": m.cost_usd,
             "latency_ms": m.latency_ms, "created_at": m.created_at.isoformat()} for m in msgs]

# ═══════════════════════════════════════════════════════════════
# CHAT PRIVADO — usuarios propios de cada bot con login (chatbots.require_login)
# ═══════════════════════════════════════════════════════════════

chat_users_router = APIRouter(prefix="/chatbots/{bot_id}/chat-users", tags=["chat-users"])

MAX_CHAT_USERS_IMPORT = 500


class ChatLoginRequest(BaseModel):
    username: str
    password: str


class ChatUserCreate(BaseModel):
    username: str
    full_name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None  # vacío = se genera una y se devuelve una sola vez


class ChatUserUpdate(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    is_active: Optional[bool] = None


class ChatUserPassword(BaseModel):
    password: Optional[str] = None  # vacío = se genera una


class ChatUsersImport(BaseModel):
    users: List[ChatUserCreate]


def _chat_user_json(u: ChatUser) -> dict:
    now = datetime.now(timezone.utc)
    return {"id": u.id, "username": u.username, "full_name": u.full_name or "", "email": u.email or "",
            "is_active": u.is_active, "locked": bool(u.locked_until and u.locked_until > now),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "created_at": u.created_at.isoformat()}


async def _new_chat_user(bot_id: str, data: ChatUserCreate, db: AsyncSession) -> tuple[ChatUser, Optional[str]]:
    """Valida y arma (sin guardar) un usuario del chat. Devuelve (usuario, contraseña generada o None)."""
    username = chat_login.normalize_username(data.username)  # ValueError con mensaje para el admin
    email = (data.email or "").strip() or None
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("El email no es válido")
    generated = None
    password = data.password
    if not password:
        password = generated = chat_login.generate_password()
    chat_login.validate_password(password)
    user = ChatUser(chatbot_id=bot_id, username=username, full_name=(data.full_name or "").strip()[:200] or None,
                    email=email, password_hash=hash_password(password))
    return user, generated


@chat_users_router.get("/")
async def list_chat_users(bot_id: str, payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    users = (await db.execute(select(ChatUser).where(ChatUser.chatbot_id == bot_id).order_by(ChatUser.username))).scalars().all()
    return [_chat_user_json(u) for u in users]


@chat_users_router.post("/", status_code=201)
async def create_chat_user(bot_id: str, data: ChatUserCreate, payload: dict = Depends(require_role("admin")),
                           db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    try:
        user, generated = await _new_chat_user(bot_id, data, db)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if await db.scalar(select(ChatUser.id).where(ChatUser.chatbot_id == bot_id, ChatUser.username == user.username)):
        raise HTTPException(409, "Ya existe un usuario con ese nombre en este bot")
    db.add(user)
    await db.commit()
    logger.info("chat_user_created", bot_id=bot_id, chat_user=user.username, by=payload["sub"])
    return {**_chat_user_json(user), "generated_password": generated}


@chat_users_router.post("/import", status_code=201)
async def import_chat_users(bot_id: str, data: ChatUsersImport, payload: dict = Depends(require_role("admin")),
                            db: AsyncSession = Depends(get_db)):
    """Alta masiva. Cada fila se valida por separado: las buenas se crean, las malas se informan."""
    await _get_owned_chatbot(bot_id, payload, db)
    if not data.users:
        raise HTTPException(400, "No hay usuarios para importar")
    if len(data.users) > MAX_CHAT_USERS_IMPORT:
        raise HTTPException(413, f"Se pueden importar hasta {MAX_CHAT_USERS_IMPORT} usuarios por vez")
    existing = set((await db.execute(select(ChatUser.username).where(ChatUser.chatbot_id == bot_id))).scalars().all())
    created, errors = [], []
    for i, row in enumerate(data.users, start=1):
        try:
            user, generated = await _new_chat_user(bot_id, row, db)
            if user.username in existing:
                raise ValueError("ya existe")
        except ValueError as e:
            errors.append({"row": i, "username": row.username, "error": str(e)})
            continue
        existing.add(user.username)
        db.add(user)
        created.append({"username": user.username, "full_name": user.full_name or "", "password": generated})
    await db.commit()
    logger.info("chat_users_imported", bot_id=bot_id, created=len(created), errors=len(errors), by=payload["sub"])
    return {"created": created, "errors": errors}


async def _chat_user_of_bot(bot_id: str, user_id: str, db: AsyncSession) -> ChatUser:
    user = await db.get(ChatUser, user_id)
    if not user or user.chatbot_id != bot_id:
        raise HTTPException(404, "Usuario no encontrado")
    return user


@chat_users_router.patch("/{user_id}")
async def update_chat_user(bot_id: str, user_id: str, data: ChatUserUpdate,
                           payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    user = await _chat_user_of_bot(bot_id, user_id, db)
    if data.full_name is not None:
        user.full_name = data.full_name.strip()[:200] or None
    if data.email is not None:
        email = data.email.strip() or None
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise HTTPException(400, "El email no es válido")
        user.email = email
    if data.is_active is not None:
        user.is_active = data.is_active
        if data.is_active:  # reactivar también destraba la cuenta
            user.failed_attempts, user.locked_until = 0, None
    await db.commit()
    return _chat_user_json(user)


@chat_users_router.post("/{user_id}/password")
async def reset_chat_user_password(bot_id: str, user_id: str, data: ChatUserPassword,
                                   payload: dict = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    """Cambia la contraseña (y destraba la cuenta). Sin `password` genera una y la devuelve una sola vez."""
    await _get_owned_chatbot(bot_id, payload, db)
    user = await _chat_user_of_bot(bot_id, user_id, db)
    generated = None
    password = data.password
    if not password:
        password = generated = chat_login.generate_password()
    try:
        chat_login.validate_password(password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    user.password_hash = hash_password(password)
    user.failed_attempts, user.locked_until = 0, None
    await db.commit()
    logger.info("chat_user_password_reset", bot_id=bot_id, chat_user=user.username, by=payload["sub"])
    return {"generated_password": generated}


@chat_users_router.delete("/{user_id}", status_code=204)
async def delete_chat_user(bot_id: str, user_id: str, payload: dict = Depends(require_role("admin")),
                           db: AsyncSession = Depends(get_db)):
    await _get_owned_chatbot(bot_id, payload, db)
    user = await _chat_user_of_bot(bot_id, user_id, db)
    await db.delete(user)  # sus conversaciones se conservan (chat_user_id queda en NULL)
    await db.commit()
    logger.info("chat_user_deleted", bot_id=bot_id, chat_user=user.username, by=payload["sub"])


def _chat_login_key(request: Request) -> str:
    return f"rl:chat_login_fail:{get_client_ip(request)}"


async def _chat_login_check_blocked(request: Request) -> None:
    """Corta si esta IP ya acumuló demasiados intentos FALLIDOS en la ventana. Solo cuentan los
    fallidos: en una oficina todos salen con la misma IP pública y los ingresos correctos no
    pueden bloquear a los demás. El bloqueo por cuenta está en chat_login.authenticate.
    Si Redis no está, no se bloquea (mismo criterio que el resto)."""
    try:
        import redis.asyncio as redis_async
        r = redis_async.from_url(settings.REDIS_URL, decode_responses=True)
        current = int(await r.get(_chat_login_key(request)) or 0)
        await r.aclose()
    except Exception:
        return
    if current >= settings.CHAT_LOGIN_RATE_LIMIT:
        raise HTTPException(429, "Demasiados intentos. Probá de nuevo en un momento.",
                            headers={"Retry-After": str(settings.CHAT_LOGIN_RATE_WINDOW_SECONDS)})


async def _chat_login_register_failure(request: Request) -> None:
    try:
        import redis.asyncio as redis_async
        r = redis_async.from_url(settings.REDIS_URL, decode_responses=True)
        key = _chat_login_key(request)
        if await r.incr(key) == 1:
            await r.expire(key, settings.CHAT_LOGIN_RATE_WINDOW_SECONDS)
        await r.aclose()
    except Exception:
        return


@chat_router.post("/{bot_id}/login")
async def chat_login_endpoint(bot_id: str, data: ChatLoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Ingreso de un usuario al chat privado de un bot. Devuelve el token que el chat manda en
    `Authorization: Bearer` en cada mensaje. Siempre el mismo error si algo falla."""
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Chatbot no disponible")
    if not bot.require_login:
        raise HTTPException(400, "Este chat no requiere ingresar con usuario")
    await _check_api_key(bot_id, request, db)
    await _chat_login_check_blocked(request)
    user = await chat_login.authenticate(db, bot_id, data.username, data.password)
    if user is None:
        await _chat_login_register_failure(request)
        logger.warning("chat_login_failed", bot_id=bot_id, ip=get_client_ip(request))
        raise HTTPException(401, "Usuario o contraseña incorrectos, o cuenta bloqueada por unos minutos")
    logger.info("chat_login_ok", bot_id=bot_id, chat_user=user.username, ip=get_client_ip(request))
    return {"token": chat_login.create_chat_token(user.id, bot_id),
            "expires_in": settings.CHAT_LOGIN_TOKEN_HOURS * 3600,
            "name": user.full_name or user.username}


# ─── Historial del usuario del chat privado ──────────────────────
# Solo lectura y solo de lo propio: la conversación tiene que ser del bot y del usuario del token.

HISTORY_TITLE_CHARS = 80
HISTORY_MAX = 50


async def _history_user(bot_id: str, request: Request, db: AsyncSession) -> ChatUser:
    bot = await db.get(Chatbot, bot_id)
    if not bot or not bot.is_active or not bot.is_public:
        raise HTTPException(404, "Chatbot no disponible")
    if not bot.require_login:
        raise HTTPException(400, "Este chat no guarda un historial por usuario")
    user = await _authorize_public_chat(bot_id, request, db)  # 401 si falta o venció la sesión
    return user


@chat_router.get("/{bot_id}/conversations")
async def my_conversations(bot_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Las conversaciones del usuario logueado, de la más reciente a la más vieja. El título es su
    primera pregunta recortada."""
    user = await _history_user(bot_id, request, db)
    convs = (await db.execute(
        select(Conversation)
        .where(Conversation.chatbot_id == bot_id, Conversation.chat_user_id == user.id, Conversation.total_messages > 0)
        .order_by(Conversation.last_activity.desc()).limit(HISTORY_MAX)
    )).scalars().all()
    titles = {}
    if convs:
        first_questions = (await db.execute(
            select(Message.conversation_id, Message.content)
            .where(Message.conversation_id.in_([c.id for c in convs]), Message.role == MessageRole.user)
            .distinct(Message.conversation_id)
            .order_by(Message.conversation_id, Message.created_at)
        )).all()
        titles = {cid: " ".join((content or "").split()) for cid, content in first_questions}
    def title(c):
        t = titles.get(c.id) or "Conversación"
        return t if len(t) <= HISTORY_TITLE_CHARS else t[:HISTORY_TITLE_CHARS - 1].rstrip() + "…"
    return [{"id": c.id, "title": title(c), "total_messages": c.total_messages,
             "started_at": c.started_at.isoformat(), "last_activity": c.last_activity.isoformat()} for c in convs]


@chat_router.get("/{bot_id}/conversations/{conv_id}")
async def my_conversation(bot_id: str, conv_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Los mensajes de una conversación propia, más el session_id para poder seguirla."""
    user = await _history_user(bot_id, request, db)
    conv = await db.get(Conversation, conv_id)
    if not conv or conv.chatbot_id != bot_id or conv.chat_user_id != user.id:
        raise HTTPException(404, "Conversación no encontrada")  # igual para "no existe" y "es de otro"
    msgs = (await db.execute(
        select(Message).where(Message.conversation_id == conv_id, Message.role != MessageRole.system)
        .order_by(Message.created_at)
    )).scalars().all()
    return {"id": conv.id, "session_id": conv.session_id,
            "messages": [{"role": m.role.value, "content": m.content, "created_at": m.created_at.isoformat()} for m in msgs]}
