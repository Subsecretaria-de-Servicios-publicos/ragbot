"""
app/core/config.py — Configuración centralizada con Pydantic Settings
"""
from functools import lru_cache
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    APP_NAME: str = "Matriabot"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    SECRET_KEY: str
    # Clave con la que se cifran los secretos guardados en la BD (API keys por bot/proveedor).
    # Vacío = se deriva de SECRET_KEY (comportamiento anterior). Recomendado definirla aparte.
    # Si se define después, lo ya cifrado sigue descifrándose (se prueba también con SECRET_KEY).
    ENCRYPTION_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    DATABASE_URL: str
    DATABASE_URL_SYNC: str

    REDIS_URL: str = "redis://localhost:6379/0"

    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    GOOGLE_API_KEY: str = ""
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    DEFAULT_EMBEDDING_PROVIDER: str = "google"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    # FIX #1: embedding-001 DEPRECADO → text-embedding-004 (768 dims)
    GOOGLE_EMBEDDING_MODEL: str = "models/gemini-embedding-001"
    EMBEDDING_DIMENSION: int = 768

    # Google embedding rate limiting (free tier = 100 req/min)
    # BATCH_SIZE: requests por lote antes de pausar
    # DELAY: segundos de pausa entre lotes (3.5s * 20 lotes = ~70 req/min, seguro)
    GOOGLE_EMBED_BATCH_SIZE: int = 20
    GOOGLE_EMBED_DELAY: float = 3.5

    CHUNK_SIZE: int = 1000
    CHUNK_OVERLAP: int = 200
    TOP_K_RESULTS: int = 5
    MAX_CONTEXT_TOKENS: int = 4000

    ALLOWED_ORIGINS: str = "http://localhost:3000"
    # Patrón (regex) para autorizar familias de dominios, además de la lista de arriba. Tiene que
    # coincidir con el origen completo. Vacío = apagado.
    ALLOWED_ORIGIN_REGEX: str = ""
    ALLOWED_METHODS: str = "GET,POST,PUT,DELETE,OPTIONS"
    ALLOWED_HEADERS: str = "*"

    UPLOAD_DIR: str = "./uploads"
    MAX_FILE_SIZE_MB: int = 50

    # PDF que sube el usuario final en el chat (ruta pública, sin login): topes más chicos que
    # la subida del admin, para acotar abuso y el costo de procesarlo en cada mensaje.
    CHAT_UPLOAD_MAX_SIZE_MB: int = 8
    CHAT_UPLOAD_MAX_PAGES: int = 30
    CHAT_UPLOAD_MAX_CHARS: int = 16000  # ~4000 tokens, mismo orden que MAX_CONTEXT_TOKENS

    # Archivos adjuntos a un formulario del bot (ej. certificado médico): no se leen ni se
    # indexan, solo quedan guardados para que el staff los revise — por eso se acepta también
    # imagen, no solo PDF (una foto del certificado es un caso común).
    FORM_FILE_MAX_SIZE_MB: int = 10

    # Chat privado (bots con login): cuentas propias de cada bot. Vigencia del token de sesión,
    # bloqueo de la cuenta tras demasiados intentos fallidos y tope de intentos por IP.
    CHAT_LOGIN_TOKEN_HOURS: int = 12
    CHAT_LOGIN_MAX_FAILURES: int = 5
    CHAT_LOGIN_LOCK_MINUTES: int = 15
    CHAT_LOGIN_RATE_LIMIT: int = 10
    CHAT_LOGIN_RATE_WINDOW_SECONDS: int = 60

    RATE_LIMIT_REQUESTS: int = 100
    RATE_LIMIT_WINDOW_SECONDS: int = 60

    # Activar SOLO si la app corre detrás de un proxy de confianza (el nginx de
    # docker-compose.yml u otro): permite leer X-Forwarded-For/X-Real-IP para
    # identificar al cliente real. Si se activa sin un proxy real por delante,
    # cualquiera puede falsificar ese header y evadir el rate limit por completo.
    TRUST_PROXY_HEADERS: bool = False

    # URL pública del API tal como la ve el navegador (incluye el prefijo si lo hay), ej.
    # https://subsecretar-ia.salta.gob.ar/ragbot. La usan la página de chat y widget.js para
    # armar las URLs de imágenes y de llamadas. Vacío = se deduce de la request.
    PUBLIC_API_URL: str = ""

    # ─── LOGIN AL DASHBOARD CON SOVRA ID ────────────────────
    # Segundo método de login (junto al de usuario/contraseña): el usuario presenta una credencial
    # verificable desde su wallet y se lo busca por el holder_did de la wallet que vinculó antes
    # (con su contraseña); el claim SOVRA_LOGIN_CLAIM (DNI) debe coincidir con el de su usuario.
    # El rol sale siempre de la tabla users. Apagado por defecto.
    SOVRA_LOGIN_ENABLED: bool = False
    SOVRA_BASE_URL: str = ""          # ej. https://test-api-sovra.flagonsa.com (solo https, o localhost)
    SOVRA_API_KEY: str = ""           # sovra_sk_... del workspace; secreto de servidor
    SOVRA_LOGIN_CLAIM: str = "dni"    # key literal del claim en el esquema de la credencial
    # Tipo de credencial (vct, ej. "EmpleadoPublico"). Opcional: se pide en el DCQL como
    # meta.vct_values, pero Sovra no informa el tipo en el resultado ni confirmó que lo haga
    # cumplir; la defensa es el holder_did vinculado, no esto.
    SOVRA_LOGIN_VCT: str = ""
    SOVRA_LOGIN_TTL_SECONDS: int = 180    # vigencia del intento de login (Sovra permite hasta 600)
    SOVRA_START_RATE_LIMIT: int = 10      # intentos de login por IP y ventana (cada uno crea una sesión en Sovra)
    SOVRA_START_RATE_WINDOW_SECONDS: int = 60
    SOVRA_HTTP_TIMEOUT_SECONDS: float = 10.0

    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = "./logs/matriabot.log"

    # ─── ALERTAS DE FALLO DEL BOT ───────────────────────────
    ALERT_EMAIL_TO: str = ""          # destinatarios separados por coma; vacío = sin mail
    ALERT_WEBHOOK_URL: str = ""       # Slack/Teams/Discord/etc. (POST JSON); vacío = sin webhook
    ALERT_COOLDOWN_SECONDS: int = 600  # una alerta por bot y tipo de error cada N segundos
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_USE_TLS: bool = True         # STARTTLS (puerto 587); con puerto 465 se usa SSL

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",")]

    @property
    def max_file_size_bytes(self) -> int:
        return self.MAX_FILE_SIZE_MB * 1024 * 1024

    @property
    def chat_upload_max_size_bytes(self) -> int:
        return self.CHAT_UPLOAD_MAX_SIZE_MB * 1024 * 1024

    @property
    def form_file_max_size_bytes(self) -> int:
        return self.FORM_FILE_MAX_SIZE_MB * 1024 * 1024


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
