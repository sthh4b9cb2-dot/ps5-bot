"""Modelo de datos de una oferta y clasificación del modelo de PS5."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textutil import norm_text

# Estado del vendedor
TIENDA = "tienda"          # vendido por la propia tienda
TERCERO = "tercero"        # vendedor externo / marketplace
DESCONOCIDO = "desconocido"


@dataclass
class Offer:
    source: str                 # "chollometro" | "web"
    key: str                    # identificador estable para no repetir avisos
    title: str
    url: str
    price: float | None
    retailer: str | None        # clave de la tienda en config (None = no permitida)
    retailer_name: str | None
    available: bool | None      # None = desconocido
    seller: str | None = None
    seller_status: str = DESCONOCIDO
    model: str | None = None
    preorder: bool = False
    condition: str = "nuevo"    # "nuevo" | "reacondicionado" | "usado"
    notes: list[str] = field(default_factory=list)


# --- Clasificación ----------------------------------------------------------
# Modelos: estandar | digital | pro (PS5) · xbox_x | xbox_x_digital (Series X) · xbox_s | xbox_s_1tb (Series S)

# Palabras que, si aparecen ANTES de la primera mención a la consola, indican accesorio o juego.
_ACCESSORY = re.compile(
    r"\b(mandos?|dualsense|controller|controlador|fundas?|carcasas?|covers?|soportes?|bases?|estacion|cargador(?:es)?"
    r"|auriculares|cascos|headset|pulse|cables?|hdmi|ventilador(?:es)?|refrigeracion|lector|unidad|discos?|ssd|nvme"
    r"|tarjeta|juegos?|mochila|maleta|bolsa|protector|pegatinas?|skin|vinilo|volante|camara|alfombrilla"
    r"|tapas?|placas?|faceplates?|joystick|grips?|adaptador|memoria|gift|card|suscripcion|plus|bateria|expansion)\b"
)
# Si aparecen en cualquier parte, se descarta (segunda mano, importaciones...)
_ALWAYS_EXCLUDE = re.compile(
    r"\b(segunda mano|usad[oa]s?|caja abierta|open box|exposicion|ksa|nordic|ee ?\.? ?uu|usa|japon|japan"
    r"|importacion|import)\b"
)
# Reacondicionadas: se aceptan como modelo, pero se marcan (y se filtran según config)
_REFURB = re.compile(r"\b(reacondicionad[oa]s?|renovad[oa]s?|refurbished|renewed|seminuev[oa]s?)\b")


def is_refurbished(text: str | None) -> bool:
    return bool(_REFURB.search(norm_text(text)))


_DIGITAL = re.compile(r"\b(digital|all ?- ?digital|sin lector|sin unidad de disco|sin disco)\b")

# PS5
_PS5 = re.compile(r"\b(ps ?5|playstation ?5)\b")
_PS5_ANCHOR = re.compile(r"\b(consola|videoconsola|console|ps ?5|playstation ?5)\b")
_PS5_EXCLUDE = re.compile(r"\b(ps ?4|xbox|switch|enhanced|portal|vr ?2|psvr)\b")
_PS5_EXPLICIT = re.compile(
    r"\b(consola|videoconsola|console)\b"
    r"|\b(ps ?5|playstation ?5)\s+(slim|pro|digital|estandar|standard|edicion|edition|modelo|chassis|chasis)\b"
    r"|\b(ps ?5|playstation ?5)\s+(con|sin)\s+(lector|disco|unidad)\b"
    r"|\bpack\b"
)
_STANDARD = re.compile(r"\b(estandar|standard|lector|disco|blu-?ray)\b")

# Xbox Series X
_XBOX = re.compile(r"\bxbox series x\b")
_XBOX_ANCHOR = re.compile(r"\b(consola|videoconsola|console|xbox series x)\b")
_XBOX_EXCLUDE = re.compile(
    r"\bseries x ?[|/] ?s\b|\bseries s\b|\bxbox one\b|\bps ?[45]\b|playstation|switch"
    r"|game ?pass|optimizad[oa]|optimized|smart delivery"
)
_XBOX_EXPLICIT = re.compile(
    r"\b(consola|videoconsola|console)\b"
    r"|\bxbox series x\s+(\d ?tb|digital|all ?- ?digital|edicion|edition|galaxy|negra|blanca|black|white|con|sin)\b"
    r"|\bpack\b"
)

# Xbox Series S
_XBOXS = re.compile(r"\bxbox series s\b")
_XBOXS_ANCHOR = re.compile(r"\b(consola|videoconsola|console|xbox series s)\b")
_XBOXS_EXCLUDE = re.compile(
    r"\bseries x\b|\bseries [sx] ?[|/] ?[sx]\b|\bxbox one\b|\bps ?[45]\b|playstation|switch"
    r"|game ?pass|optimizad[oa]|optimized|smart delivery"
)
_XBOXS_EXPLICIT = re.compile(
    r"\b(consola|videoconsola|console)\b"
    r"|\bxbox series s\s+(\d+ ?(gb|tb)|digital|edicion|edition|negra|blanca|black|white|robot|carbon|con|sin)\b"
    r"|\bpack\b"
)


def _is_console(t: str, family, anchor_re, exclude_re, explicit_re, price, min_console_price) -> bool:
    if not family.search(t) or _ALWAYS_EXCLUDE.search(t) or exclude_re.search(t):
        return False
    anchor = anchor_re.search(t)
    acc = _ACCESSORY.search(t)
    if acc and anchor and acc.start() < anchor.start():
        return False
    if explicit_re.search(t):
        return True
    # Títulos escuetos tipo "PS5 a 549€": se aceptan solo si el precio es de consola
    # (más bajo si es reacondicionada).
    if price is None or min_console_price is None or acc:
        return False
    return price >= (min_console_price * 0.6 if _REFURB.search(t) else min_console_price)


def is_ps5_console(title: str, price: float | None = None, min_console_price: float | None = None) -> bool:
    return _is_console(norm_text(title), _PS5, _PS5_ANCHOR, _PS5_EXCLUDE, _PS5_EXPLICIT, price, min_console_price)


def is_xbox_series_x(title: str, price: float | None = None, min_console_price: float | None = None) -> bool:
    return _is_console(norm_text(title), _XBOX, _XBOX_ANCHOR, _XBOX_EXCLUDE, _XBOX_EXPLICIT, price, min_console_price)


def is_xbox_series_s(title: str, price: float | None = None, min_console_price: float | None = None) -> bool:
    return _is_console(norm_text(title), _XBOXS, _XBOXS_ANCHOR, _XBOXS_EXCLUDE, _XBOXS_EXPLICIT, price, min_console_price)


def classify_model(title: str, price: float | None = None, min_console_price: float | None = None,
                   extra_text: str = "") -> str | None:
    """Devuelve el modelo ('estandar', 'digital', 'pro', 'xbox_x', 'xbox_x_digital', 'xbox_s', 'xbox_s_1tb') o None
    si no es una consola nueva de las que vigilamos."""
    t = norm_text(title)
    if is_xbox_series_s(title, price, min_console_price):
        # Sin capacidad indicada se compara con el modelo más barato (512 GB)
        return "xbox_s_1tb" if re.search(r"\b1 ?tb\b", t) else "xbox_s"
    if is_xbox_series_x(title, price, min_console_price):
        # La edición 2 TB Galaxy se compara con el PVP de la Series X normal (más barato = chollo)
        return "xbox_x_digital" if _DIGITAL.search(t) else "xbox_x"
    if not is_ps5_console(title, price, min_console_price):
        return None
    # Solo cuenta "pro" pegado a PS5/PlayStation 5 o "modelo pro" (evita "mando pro", etc.)
    if re.search(r"\b(ps ?5|playstation ?5)\b[^,+]{0,25}\bpro\b", t) or re.search(r"\bmodelo pro\b", t):
        return "pro"
    if _DIGITAL.search(t):
        return "digital"
    if _STANDARD.search(t):
        return "estandar"
    # Título ambiguo: miramos la descripción (si la hay)
    x = norm_text(extra_text)
    if x:
        if re.search(r"\b(ps ?5|playstation ?5) pro\b", x):
            return "pro"
        if _DIGITAL.search(x) and not _STANDARD.search(x):
            return "digital"
    return "estandar"
