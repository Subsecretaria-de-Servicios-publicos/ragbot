"""app/core/net.py — Resolución de la IP real del cliente detrás de un proxy."""
import ipaddress
import time
from typing import Optional

import structlog
from fastapi import Request

from app.core.config import settings

logger = structlog.get_logger()
_last_warning = 0.0  # para no llenar el log: un aviso cada 10 minutos como máximo
WARNING_EVERY_SECONDS = 600


def valid_ip(value: Optional[str]) -> Optional[str]:
    """La IP normalizada si `value` es una dirección válida, o None. Algunos proxies mandan
    basura en el lugar de la IP (por ejemplo el texto "(null)") o le agregan el puerto."""
    v = (value or "").strip().strip('"')
    if v.startswith("[") and "]" in v:           # [::1]:1234
        v = v[1:v.index("]")]
    elif v.count(":") == 1 and "." in v:         # 1.2.3.4:1234
        v = v.split(":")[0]
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        return None


def get_client_ip(request: Request) -> str:
    """IP del cliente para rate limiting y logging.

    Si TRUST_PROXY_HEADERS está activo (la app corre detrás del nginx de
    docker-compose.yml u otro proxy de confianza), usa X-Forwarded-For/X-Real-IP
    para identificar al cliente real en vez del proxy. Si no, usa la conexión TCP
    directa: confiar en esos headers sin un proxy real por delante permitiría a
    cualquiera falsificarlos y evadir el rate limit.

    Se toma la primera dirección *válida* de X-Forwarded-For; los valores que no son una IP
    se descartan. Si no hay ninguna, se cae a la conexión directa (la del proxy), que es
    honesta aunque no identifique al visitante.
    """
    global _last_warning
    if settings.TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for")
        real_ip = request.headers.get("x-real-ip")
        for candidate in (forwarded or "").split(","):
            ip = valid_ip(candidate)
            if ip:
                return ip
        ip = valid_ip(real_ip)
        if ip:
            return ip
        if (forwarded or real_ip) and time.monotonic() - _last_warning > WARNING_EVERY_SECONDS:
            _last_warning = time.monotonic()
            logger.warning("proxy_sin_ip_valida", x_forwarded_for=(forwarded or "")[:200],
                           x_real_ip=(real_ip or "")[:100],
                           conexion=request.client.host if request.client else None)
    return request.client.host if request.client else "unknown"
