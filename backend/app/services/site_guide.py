"""Guía del sitio: el bot puede señalar elementos y llevar al usuario por las páginas del sitio
donde está embebido el widget.

El admin carga un MAPA (widget_config["site_guide"]): lista de destinos {id, title, page, selector,
description}. El modelo solo ve ese mapa y responde pasos que citan ids del mapa; nunca inventa ni
emite selectores ni URLs. El backend descarta todo id que no esté en el mapa, y el widget resuelve
cada id a su página/selector desde la configuración (la navegación queda limitada al mismo sitio).
"""
import json
import re
from typing import Any, Optional

MAX_TARGETS = 60
MAX_STEPS = 6
MAX_STEP_TEXT = 220

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_PAGE_RE = re.compile(r"^/[A-Za-z0-9_\-./~%#?=&+@:,!*$()\[\]]*$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean(value: Any, limit: int) -> str:
    return _CTRL_RE.sub(" ", str(value or "")).strip()[:limit]


def normalize_page(page: Any) -> Optional[str]:
    """Ruta relativa al sitio ('/tramites', '/#/turnos'). Rechaza URLs absolutas, '//host' y '\\'."""
    p = _clean(page, 200)
    if not p or p.startswith("//") or "\\" in p or not _PAGE_RE.match(p):
        return None
    return p


def normalize_guide(raw: Any) -> dict:
    """Valida y limpia el mapa que envía el admin. Tira ValueError con un mensaje legible."""
    if not isinstance(raw, dict):
        raise ValueError("La guía del sitio tiene un formato inválido")
    raw_targets = raw.get("targets") or []
    if not isinstance(raw_targets, list):
        raise ValueError("La guía del sitio tiene un formato inválido")
    if len(raw_targets) > MAX_TARGETS:
        raise ValueError(f"La guía admite hasta {MAX_TARGETS} destinos")
    targets, seen = [], set()
    for i, t in enumerate(raw_targets, 1):
        if not isinstance(t, dict):
            raise ValueError(f"Destino {i}: formato inválido")
        tid = _clean(t.get("id"), 40).lower()
        title = _clean(t.get("title"), 100)
        if not title:
            raise ValueError(f"Destino {i}: falta el título")
        if not _ID_RE.match(tid):
            raise ValueError(f"Destino «{title}»: identificador inválido")
        if tid in seen:
            raise ValueError(f"Destino «{title}»: identificador repetido")
        seen.add(tid)
        page_raw = _clean(t.get("page"), 200)
        page = normalize_page(page_raw) if page_raw else None
        if page_raw and not page:
            raise ValueError(f"Destino «{title}»: la página debe ser una ruta del sitio que empiece con / (ej: /tramites)")
        selector = _clean(t.get("selector"), 200)
        if not page and not selector:
            raise ValueError(f"Destino «{title}»: indicá una página, un selector o ambos")
        targets.append({
            "id": tid, "title": title, "page": page or "", "selector": selector,
            "description": _clean(t.get("description"), 300),
        })
    return {"enabled": bool(raw.get("enabled")) and bool(targets), "targets": targets}


def active_targets(widget_config: Optional[dict]) -> list[dict]:
    """Destinos válidos de un bot con la guía activa ([] si está apagada o vacía)."""
    guide = (widget_config or {}).get("site_guide")
    if not isinstance(guide, dict) or not guide.get("enabled"):
        return []
    try:
        return normalize_guide(guide)["targets"]
    except ValueError:
        return []


def public_targets(widget_config: Optional[dict]) -> Optional[dict]:
    """Lo que recibe el widget: id → {title, page, selector}. Sin descripciones largas."""
    targets = active_targets(widget_config)
    if not targets:
        return None
    return {t["id"]: {"title": t["title"], "page": t["page"], "selector": t["selector"]} for t in targets}


def sanitize_current_page(page: Any) -> Optional[str]:
    """Página donde está el visitante (la informa el navegador: es dato no confiable)."""
    if not isinstance(page, str):
        return None
    return normalize_page(page)


def prompt_block(targets: list[dict], current_page: Optional[str]) -> str:
    lines = []
    for t in targets:
        where = f" (página {t['page']})" if t["page"] else ""
        desc = f": {t['description']}" if t["description"] else ""
        lines.append(f'- id "{t["id"]}": {t["title"]}{where}{desc}')
    here = f'\nEl usuario está viendo ahora la página "{current_page}".' if current_page else ""
    return (
        "\n\nMAPA DEL SITIO (guía visual): el sitio donde está este chat tiene los siguientes destinos."
        + here + "\n" + "\n".join(lines) + "\n"
        'Cuando el usuario pregunte cómo hacer algo, dónde encontrar algo o cómo se usa el sitio, y haya '
        'destinos del mapa que sirvan, además de explicarlo en "answer" agregá al JSON el campo '
        '"guide": lista ordenada (máximo ' + str(MAX_STEPS) + ' pasos) de objetos '
        '{"target": "<id del mapa>", "text": "indicación corta para ese paso"}. '
        "Usá SOLO ids que figuren arriba, nunca inventes ids, páginas ni selectores. "
        'Si ningún destino aplica a la consulta, omití "guide" o dejalo como [].'
    )


def extract_steps(raw: str, valid_ids: set[str]) -> list[dict]:
    """Pasos 'guide' de la respuesta del modelo, filtrados contra el mapa del bot."""
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(raw[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return []
    steps = data.get("guide") if isinstance(data, dict) else None
    if not isinstance(steps, list):
        return []
    out = []
    for s in steps:
        if not isinstance(s, dict):
            continue
        tid = str(s.get("target") or "").strip().lower()
        if tid not in valid_ids:
            continue
        out.append({"target": tid, "text": _clean(s.get("text"), MAX_STEP_TEXT)})
        if len(out) >= MAX_STEPS:
            break
    return out
