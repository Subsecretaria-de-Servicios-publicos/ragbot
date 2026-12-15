"""
app/services/conversation_export.py — Excel (.xlsx) con conversaciones y mensajes.

Los mensajes los escribe el visitante del chat público, así que son datos no confiables: una
celda que empieza con "=" se ejecutaría como fórmula al abrir el archivo (inyección de fórmulas).
Por eso todo texto se guarda como cadena explícita, nunca como fórmula.
"""
import io
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font

# Argentina no tiene horario de verano: un desfase fijo alcanza y no depende de tzdata
AR_TZ = timezone(timedelta(hours=-3))
MAX_CELL_CHARS = 32000  # Excel admite 32.767 por celda

ROLE_LABELS = {"user": "Usuario", "assistant": "Bot", "system": "Sistema"}

CONV_HEADERS = ["Bot", "ID conversación", "Sesión", "Inicio", "Última actividad", "Mensajes", "Tokens"]
MSG_HEADERS = ["Bot", "ID conversación", "Fecha", "Quién", "Mensaje", "Modelo", "Tokens", "Costo USD", "Latencia (ms)"]


def _local(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(AR_TZ).replace(tzinfo=None)  # Excel no admite fechas con zona


def _text(ws, value) -> WriteOnlyCell:
    cell = WriteOnlyCell(ws, value=ILLEGAL_CHARACTERS_RE.sub("", str(value or ""))[:MAX_CELL_CHARS])
    cell.data_type = "s"  # cadena fija: aunque empiece con "=", no se interpreta como fórmula
    return cell


def _value(ws, value):
    if value is None:
        return None
    if isinstance(value, datetime):
        cell = WriteOnlyCell(ws, value=_local(value))
        cell.number_format = "dd/mm/yyyy hh:mm:ss"
        return cell
    if isinstance(value, (int, float)):
        return value
    return _text(ws, value)


def _header(ws, names):
    cells = []
    for n in names:
        c = WriteOnlyCell(ws, value=n)
        c.font = Font(bold=True)
        cells.append(c)
    return cells


def build_xlsx(conversations: Iterable[dict], messages: Iterable[dict]) -> bytes:
    """conversations: dicts con las claves de CONV_HEADERS en orden de columnas (ver abajo).
    messages: ídem para MSG_HEADERS. Ambos se recorren una sola vez."""
    wb = Workbook(write_only=True)
    ws_c = wb.create_sheet("Conversaciones")
    ws_c.freeze_panes = "A2"
    for col, width in zip("ABCDEFG", (28, 38, 26, 20, 20, 11, 10)):
        ws_c.column_dimensions[col].width = width
    ws_c.append(_header(ws_c, CONV_HEADERS))
    for c in conversations:
        ws_c.append([_value(ws_c, v) for v in (
            c["bot"], c["id"], c["session_id"], c["started_at"], c["last_activity"],
            c["total_messages"], c["total_tokens"])])

    ws_m = wb.create_sheet("Mensajes")
    ws_m.freeze_panes = "A2"
    for col, width in zip("ABCDEFGHI", (28, 38, 20, 10, 90, 24, 10, 12, 13)):
        ws_m.column_dimensions[col].width = width
    ws_m.append(_header(ws_m, MSG_HEADERS))
    for m in messages:
        ws_m.append([_value(ws_m, v) for v in (
            m["bot"], m["conversation_id"], m["created_at"], ROLE_LABELS.get(m["role"], m["role"]),
            m["content"], m["model_used"], m["total_tokens"], m["cost_usd"], m["latency_ms"])])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
