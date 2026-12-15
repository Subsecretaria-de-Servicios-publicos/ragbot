"""
app/models/ — Todos los modelos SQLAlchemy con pgvector
"""
import uuid
from datetime import datetime, timezone
from typing import Optional, List
from sqlalchemy import (
    String, Text, Boolean, Integer, BigInteger, Float, DateTime,
    ForeignKey, JSON, Enum as SAEnum, UniqueConstraint, Index, Numeric
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector
import enum

from app.db.session import Base


def utcnow():
    return datetime.now(timezone.utc)


def new_uuid():
    return str(uuid.uuid4())


# ─── Enums ───────────────────────────────────────────────────
class UserRole(str, enum.Enum):
    superadmin = "superadmin"
    admin = "admin"
    operator = "operator"
    viewer = "viewer"


class AIProvider(str, enum.Enum):
    openai = "openai"
    anthropic = "anthropic"
    google = "google"
    ollama = "ollama"


class DocumentStatus(str, enum.Enum):
    pending = "pending"
    processing = "processing"
    ready = "ready"
    error = "error"


class MessageRole(str, enum.Enum):
    user = "user"
    assistant = "assistant"
    system = "system"


# ─── User ────────────────────────────────────────────────────
class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[Optional[str]] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(SAEnum(UserRole), default=UserRole.viewer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # DNI (solo dígitos) de la credencial de Sovra ID. Lo puede cargar un admin o salir de la vinculación.
    sovra_identifier: Mapped[Optional[str]] = mapped_column(String(20), unique=True)
    # holder_did de la wallet vinculada: es lo que ata el login por Sovra ID a este usuario (Sovra no
    # informa el emisor, así que el DNI solo no alcanza). NULL = no puede usar ese login. Cambia si
    # el usuario cambia de wallet: lo desvincula un admin y se vuelve a vincular.
    sovra_holder_did: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    chatbots: Mapped[List["Chatbot"]] = relationship("Chatbot", back_populates="owner")


class SovraLoginSession(Base):
    """Un intento de login al dashboard con Sovra ID. `id` es el login_id que ve el navegador;
    el navegador además recibe un poll_secret (solo se guarda su hash) para consultar el estado,
    así que conocer el login_id no alcanza. Estados: pending → verified → consumed (un solo uso);
    failed y expired son terminales.

    `purpose` distingue 'login' (entrar al dashboard) de 'link' (un usuario ya logueado vincula su
    DNI a su cuenta; `link_user_id` sale del token de quien lo inició, nunca del navegador)."""
    __tablename__ = "sovra_login_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    sovra_session_id: Mapped[str] = mapped_column(String(36), nullable=False)
    poll_secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(10), nullable=False, default="login")
    link_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    error: Mapped[Optional[str]] = mapped_column(String(100))  # motivo interno; al navegador nunca se le muestra
    ip_address: Mapped[Optional[str]] = mapped_column(String(45))
    user_agent: Mapped[Optional[str]] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ─── Chatbot ─────────────────────────────────────────────────
class Chatbot(Base):
    __tablename__ = "chatbots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    owner_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    # Chat privado: exige ingresar con un usuario del bot (ChatUser) antes de poder conversar.
    require_login: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    # AI Config
    ai_provider: Mapped[AIProvider] = mapped_column(SAEnum(AIProvider), default=AIProvider.google)
    ai_model: Mapped[str] = mapped_column(String(100), default="gemini-2.5-flash-lite")
    temperature: Mapped[float] = mapped_column(Float, default=0.7)
    max_tokens: Mapped[int] = mapped_column(Integer, default=1000)

    # Personality
    system_prompt: Mapped[Optional[str]] = mapped_column(Text)
    welcome_message: Mapped[str] = mapped_column(Text, default="¡Hola! ¿En qué puedo ayudarte?")
    bot_name: Mapped[str] = mapped_column(String(100), default="Asistente")
    bot_avatar_url: Mapped[Optional[str]] = mapped_column(String(500))
    org_logo_url: Mapped[Optional[str]] = mapped_column(String(500))  # logo del organismo/secretaría dueña del bot

    # Widget Config (JSON)
    widget_config: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    # Ejemplo: {"primary_color": "#3B82F6", "position": "bottom-right", "show_branding": true}

    # Preguntas disparadoras (hasta 3) que se muestran como botones al inicio del chat, para
    # guiar al usuario sobre qué puede preguntarle al bot. Ej: ["¿Quién fue Güemes?", ...]
    suggested_questions: Mapped[Optional[list]] = mapped_column(JSONB)

    # Contacto para intervención humana (opcional, ambos): se muestran como botón en el chat
    # para que el usuario escale la consulta. contact_whatsapp se guarda solo dígitos (con
    # código de país, sin '+'), listo para armar el link wa.me.
    contact_email: Mapped[Optional[str]] = mapped_column(String(255))
    contact_whatsapp: Mapped[Optional[str]] = mapped_column(String(20))

    # Permite que el usuario final suba un PDF en el chat para preguntar sobre su contenido.
    # El texto extraído se guarda por conversación (Conversation.uploaded_doc_*), NO se indexa
    # en la base de conocimiento del bot ni queda disponible para otras conversaciones.
    allow_user_uploads: Mapped[bool] = mapped_column(Boolean, default=False)

    # Búsqueda en internet (tool del proveedor, no una integración propia). Solo Anthropic
    # respeta un tope de búsquedas por respuesta (web_search_max_uses, None = usa el default del
    # proveedor); en Google y OpenAI el campo se guarda pero no hay forma de hacerlo cumplir —
    # ver ai_service.py. El único freno real ahí es el límite mensual de tokens del bot.
    allow_web_search: Mapped[bool] = mapped_column(Boolean, default=False)
    web_search_max_uses: Mapped[Optional[int]] = mapped_column(Integer)

    # RAG Config
    top_k: Mapped[int] = mapped_column(Integer, default=5)
    similarity_threshold: Mapped[float] = mapped_column(Float, default=0.7)

    # API key propia del bot (del proveedor de IA elegido). Se guarda cifrada y NUNCA se devuelve
    # por la API: solo un indicador de que existe y los últimos 4 caracteres para identificarla.
    ai_api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text)
    ai_api_key_hint: Mapped[Optional[str]] = mapped_column(String(8))
    ai_api_key_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ai_api_key_updated_by: Mapped[Optional[str]] = mapped_column(String(36))

    # Control de gasto: límite mensual de tokens (NULL = sin límite) y consumo del mes en curso.
    monthly_token_limit: Mapped[Optional[int]] = mapped_column(BigInteger)
    usage_month: Mapped[Optional[str]] = mapped_column(String(7))  # "YYYY-MM" (UTC) al que corresponde el contador
    usage_month_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    usage_alert_level: Mapped[int] = mapped_column(Integer, default=0)  # 0 | 80 | 100: último aviso enviado este mes
    usage_month_cost_usd: Mapped[float] = mapped_column(Numeric(18, 10, asdecimal=False), default=0)  # costo estimado del mes

    # Stats
    total_conversations: Mapped[int] = mapped_column(Integer, default=0)
    total_messages: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    # Desglose del consumo histórico: entrada/salida del LLM, embeddings (preguntas + ingesta) y costo estimado.
    total_prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    total_completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    total_embedding_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    total_web_searches: Mapped[int] = mapped_column(BigInteger, default=0)
    total_cost_usd: Mapped[float] = mapped_column(Numeric(18, 10, asdecimal=False), default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    owner: Mapped["User"] = relationship("User", back_populates="chatbots")
    documents: Mapped[List["Document"]] = relationship("Document", back_populates="chatbot", cascade="all, delete-orphan")
    # passive_deletes: al borrar el bot, deja que la FK ON DELETE CASCADE de la base borre las
    # conversaciones (y sus mensajes, en cascada) en vez de que el ORM las cargue una por una.
    conversations: Mapped[List["Conversation"]] = relationship("Conversation", back_populates="chatbot", passive_deletes=True)


# ─── Document ────────────────────────────────────────────────
class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    mime_type: Mapped[str] = mapped_column(String(100), default="application/pdf")
    status: Mapped[DocumentStatus] = mapped_column(SAEnum(DocumentStatus), default=DocumentStatus.pending)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    # "upload" = PDF/TXT/DOCX subido por un admin (el caso normal). "knowledge_table" = el
    # documento "virtual" que agrupa los chunks de una KnowledgeTable (no tiene archivo real en
    # disco). Se usa para que la pestaña Documentos no los muestre ni se puedan borrar ahí —
    # se gestionan desde Base de conocimiento, que al borrar la tabla borra este Document también.
    source: Mapped[str] = mapped_column(String(20), default="upload")
    uploaded_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    chatbot: Mapped["Chatbot"] = relationship("Chatbot", back_populates="documents")
    chunks: Mapped[List["DocumentChunk"]] = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")


# ─── DocumentChunk (con vector pgvector) ─────────────────────
class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"))
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    page_number: Mapped[Optional[int]] = mapped_column(Integer)
    chunk_metadata: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)

    # Vector embedding — dimensión configurable
    embedding = mapped_column(Vector(3072), nullable=False)  # Cambiar si se usa otro modelo

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped["Document"] = relationship("Document", back_populates="chunks")

    __table_args__ = (
        Index("ix_chunks_chatbot_id", "chatbot_id"),
        # Índice HNSW para búsqueda de similitud rápida
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


# ─── Conversation ─────────────────────────────────────────────
class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    session_id: Mapped[str] = mapped_column(String(100), nullable=False)
    user_identifier: Mapped[Optional[str]] = mapped_column(String(255))  # email o fingerprint
    # Usuario del chat que la inició (bots con login); NULL en el chat público.
    chat_user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("chat_users.id", ondelete="SET NULL"))
    ip_address: Mapped[Optional[str]] = mapped_column(String(45))
    user_agent: Mapped[Optional[str]] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    total_messages: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_activity: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # PDF subido por el usuario en esta conversación puntual (texto ya extraído y acotado).
    # Se usa como contexto extra en el chat; una subida nueva reemplaza a la anterior.
    uploaded_doc_filename: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_doc_text: Mapped[Optional[str]] = mapped_column(Text)

    chatbot: Mapped["Chatbot"] = relationship("Chatbot", back_populates="conversations")
    messages: Mapped[List["Message"]] = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")


# ─── Message ─────────────────────────────────────────────────
class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(String(36), ForeignKey("conversations.id", ondelete="CASCADE"))
    role: Mapped[MessageRole] = mapped_column(SAEnum(MessageRole), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # Metadata del LLM
    model_used: Mapped[Optional[str]] = mapped_column(String(100))
    provider_used: Mapped[Optional[str]] = mapped_column(String(50))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)  # prompt + completion + embeddings del turno
    embedding_tokens: Mapped[int] = mapped_column(Integer, default=0)  # embedding de la pregunta
    web_searches: Mapped[int] = mapped_column(Integer, default=0)  # búsquedas en internet de esta respuesta
    cost_usd: Mapped[Optional[float]] = mapped_column(Numeric(14, 10, asdecimal=False))  # NULL = modelo sin precio cargado
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer)

    # Chunks usados para generar la respuesta
    retrieved_chunks: Mapped[Optional[list]] = mapped_column(JSONB)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")


# ─── APIKey ───────────────────────────────────────────────────
class APIKey(Base):
    """Claves API para acceso externo al chatbot (sitios embebidos)."""
    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    key_hash: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="Default")
    allowed_origins: Mapped[Optional[list]] = mapped_column(JSONB)  # Lista de dominios permitidos
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_used: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    requests_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ─── AIProviderConfig ─────────────────────────────────────────
class AIProviderConfig(Base):
    """Configuración global por proveedor de IA: API key (cifrada) y caché de modelos
    disponibles, gestionada por superadmin desde el panel de 'Proveedores de IA'."""
    __tablename__ = "ai_provider_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    provider: Mapped[AIProvider] = mapped_column(SAEnum(AIProvider), unique=True, nullable=False)
    api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text)
    base_url: Mapped[Optional[str]] = mapped_column(String(500))  # usado por Ollama
    models: Mapped[Optional[list]] = mapped_column(JSONB)  # caché de ids de modelos disponibles
    models_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ─── ChatbotAssignment ────────────────────────────────────────
class ChatUser(Base):
    """Persona habilitada para conversar con UN bot con login (chatbots.require_login). Son
    cuentas propias de ese bot: no son usuarios del dashboard y no sirven para otro bot."""
    __tablename__ = "chat_users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"), nullable=False)
    username: Mapped[str] = mapped_column(String(100), nullable=False)  # siempre en minúsculas
    full_name: Mapped[Optional[str]] = mapped_column(String(200))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("chatbot_id", "username", name="uq_chat_user_bot_username"),
    )


class ChatbotAssignment(Base):
    """Da acceso a un usuario (no dueño) a un chatbot puntual — separa 'qué puede hacer'
    (el rol global: operator/viewer/...) de 'sobre qué bot puede hacerlo'."""
    __tablename__ = "chatbot_assignments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("chatbot_id", "user_id", name="uq_chatbot_assignment"),
    )


class ContactRequestStatus(str, enum.Enum):
    pending = "pending"
    resolved = "resolved"


# ─── HumanContactRequest ──────────────────────────────────────
class HumanContactRequest(Base):
    """Formulario de 'hablar con una persona' que completa el usuario final en el chat cuando
    el bot no le alcanza. Se guarda para verlo desde el dashboard (por bot, y global para
    superadmin) y se avisa por mail a bot.contact_email (best-effort, no bloquea el guardado)."""
    __tablename__ = "human_contact_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("conversations.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(20))  # solo dígitos con código de país, como contact_whatsapp
    question: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ContactRequestStatus] = mapped_column(SAEnum(ContactRequestStatus), default=ContactRequestStatus.pending)
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)  # para diagnosticar si el SMTP falló
    ip_address: Mapped[Optional[str]] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Quién la marcó resuelta y cuándo (se completa solo al pasar a 'resolved'; se limpia si
    # se reabre a 'pending', así siempre refleja la resolución vigente, no el historial).
    resolved_by: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    chatbot: Mapped["Chatbot"] = relationship("Chatbot")
    resolver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[resolved_by])


# ─── BotFile ────────────────────────────────────────────────
class BotFile(Base):
    """PDF descargable que el admin carga por bot (formularios, guías, etc.) — distinto de los
    Document de la base de conocimiento: este NO se chunkea ni se embebe, solo se ofrece como
    link cuando el usuario lo pide ('descargame el formulario de reclamo'). title/description
    son lo que el bot lee para decidir cuál ofrecer; se sirve público desde /static."""
    __tablename__ = "bot_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)  # nombre en disco (uuid.pdf)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[Optional[str]] = mapped_column(String(36))

    chatbot: Mapped["Chatbot"] = relationship("Chatbot")


# ─── BotForm ────────────────────────────────────────────────
class FormFieldType(str, enum.Enum):
    text = "text"
    number = "number"
    email = "email"
    file = "file"


class BotForm(Base):
    """Formulario que arma el admin para que el bot le pida datos estructurados al usuario final
    (ej. 'Certificado médico': DNI, nombre, adjuntar el PDF). Los campos los define el admin, no
    son fijos. Las respuestas quedan para que el staff las revise desde el dashboard — el bot no
    vuelve a consultarlas."""
    __tablename__ = "bot_forms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)  # texto que ve el usuario antes de los campos
    success_message: Mapped[Optional[str]] = mapped_column(Text)  # al enviar; default genérico si no se carga
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    created_by: Mapped[Optional[str]] = mapped_column(String(36))

    chatbot: Mapped["Chatbot"] = relationship("Chatbot")
    fields: Mapped[List["BotFormField"]] = relationship(
        "BotFormField", back_populates="form", cascade="all, delete-orphan", order_by="BotFormField.order")
    submissions: Mapped[List["BotFormSubmission"]] = relationship(
        "BotFormSubmission", back_populates="form", cascade="all, delete-orphan")


class BotFormField(Base):
    """Un campo del formulario, en el orden en que lo arma el admin. `key` es el nombre interno
    (se usa para guardar la respuesta y para el multipart del envío); `label` es lo que ve el
    usuario."""
    __tablename__ = "bot_form_fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    form_id: Mapped[str] = mapped_column(String(36), ForeignKey("bot_forms.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    field_type: Mapped[FormFieldType] = mapped_column(SAEnum(FormFieldType), nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    help_text: Mapped[Optional[str]] = mapped_column(String(300))
    order: Mapped[int] = mapped_column(Integer, default=0)

    form: Mapped["BotForm"] = relationship("BotForm", back_populates="fields")


class BotFormSubmission(Base):
    """Una respuesta del formulario, completada por el usuario final en el chat. `data` guarda los
    campos de texto/número/email (clave = BotFormField.key); los archivos van en `files`. Mismo
    flujo de revisión que HumanContactRequest: pending/resolved, lo gestiona el staff del bot."""
    __tablename__ = "bot_form_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    form_id: Mapped[str] = mapped_column(String(36), ForeignKey("bot_forms.id", ondelete="CASCADE"))
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("conversations.id", ondelete="SET NULL"))
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[ContactRequestStatus] = mapped_column(SAEnum(ContactRequestStatus), default=ContactRequestStatus.pending)
    ip_address: Mapped[Optional[str]] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_by: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    form: Mapped["BotForm"] = relationship("BotForm", back_populates="submissions")
    chatbot: Mapped["Chatbot"] = relationship("Chatbot")
    resolver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[resolved_by])
    files: Mapped[List["BotFormSubmissionFile"]] = relationship(
        "BotFormSubmissionFile", back_populates="submission", cascade="all, delete-orphan")


class BotFormSubmissionFile(Base):
    """Un archivo adjunto a una respuesta (ej. el certificado médico). Puede haber más de un
    campo tipo 'file' por formulario, field_key dice a cuál corresponde. Se sirve solo a usuarios
    con acceso al bot (no es público como BotFile): puede ser información sensible."""
    __tablename__ = "bot_form_submission_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    submission_id: Mapped[str] = mapped_column(String(36), ForeignKey("bot_form_submissions.id", ondelete="CASCADE"))
    field_key: Mapped[str] = mapped_column(String(100), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)  # nombre en disco (uuid.ext)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[Optional[str]] = mapped_column(String(100))
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    submission: Mapped["BotFormSubmission"] = relationship("BotFormSubmission", back_populates="files")


# ─── KnowledgeTable ─────────────────────────────────────────
class KnowledgeFieldType(str, enum.Enum):
    text = "text"
    number = "number"
    email = "email"
    date = "date"


class KnowledgeTable(Base):
    """Base de conocimiento estructurada que arma el admin (ej. "Empleados", "Trámites",
    "Oficinas"): columnas a elección y filas. El bot la consulta para responder preguntas —
    no es un formulario para el usuario final, es información que carga el admin.

    Técnicamente cada fila es un chunk más del mismo pipeline de RAG que los documentos: se
    guarda como texto en un Document "virtual" (1 por tabla, sin archivo real) y se embebe con
    la misma key del bot. RAGService.search() ya las encuentra junto con los PDF, sin tocar el
    chat ni el widget."""
    __tablename__ = "knowledge_tables"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    chatbot_id: Mapped[str] = mapped_column(String(36), ForeignKey("chatbots.id", ondelete="CASCADE"))
    document_id: Mapped[str] = mapped_column(String(36), ForeignKey("documents.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    created_by: Mapped[Optional[str]] = mapped_column(String(36))

    chatbot: Mapped["Chatbot"] = relationship("Chatbot")
    document: Mapped["Document"] = relationship("Document")
    fields: Mapped[List["KnowledgeField"]] = relationship(
        "KnowledgeField", back_populates="table", cascade="all, delete-orphan", order_by="KnowledgeField.order")
    rows: Mapped[List["KnowledgeRow"]] = relationship(
        "KnowledgeRow", back_populates="table", cascade="all, delete-orphan")


class KnowledgeField(Base):
    """Una columna de la tabla. Solo se pueden AGREGAR después de creada — no borrar ni
    renombrar: si se les cambiara la key, las filas ya cargadas quedarían con datos guardados
    bajo una clave que ya no existe. Para cambiar el esquema, se borra la tabla y se crea otra."""
    __tablename__ = "knowledge_fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    table_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_tables.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    field_type: Mapped[KnowledgeFieldType] = mapped_column(SAEnum(KnowledgeFieldType), nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0)

    table: Mapped["KnowledgeTable"] = relationship("KnowledgeTable", back_populates="fields")


class KnowledgeRow(Base):
    """Una fila (clave de KnowledgeField.key -> valor). chunk_id apunta al DocumentChunk que
    representa esta fila en la búsqueda del bot — se reembebe cada vez que se edita la fila."""
    __tablename__ = "knowledge_rows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    table_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_tables.id", ondelete="CASCADE"))
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    chunk_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("document_chunks.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    created_by: Mapped[Optional[str]] = mapped_column(String(36))

    table: Mapped["KnowledgeTable"] = relationship("KnowledgeTable", back_populates="rows")
