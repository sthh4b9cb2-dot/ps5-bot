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
    notes: list[str] = field(default_factory=list)


# --- Clasificación ----------------------------------------------------------

_ANCHOR = re.compile(r"\b(consola|videoconsola|console|ps ?5|playstation ?5)\b")
_PS5 = re.compile(r"\b(ps ?5|playstation ?5)\b")
_CONSOLE_EXPLICIT = re.compile(
    r"\b(consola|videoconsola|console)\b"
    r"|\b(ps ?5|playstation ?5)\s+(slim|pro|digital|estandar|standard|edicion|edition|modelo|chassis|chasis)\b"
    r"|\b(ps ?5|playstation ?5)\s+(con|sin)\s+(lector|disco|unidad)\b"
    r"|\bpack\b"
)
# Palabras que, si aparecen ANTES de la primera mención a consola/PS5, indican accesorio o juego.
_ACCESSORY = re.compile(
    r"\b(mandos?|dualsense|controller|controlador|fundas?|carcasas?|covers?|soportes?|bases?|estacion|cargador(?:es)?"
    r"|auriculares|cascos|headset|pulse|cables?|hdmi|ventilador(?:es)?|refrigeracion|lector|unidad|discos?|ssd|nvme"
    r"|tarjeta|juegos?|mochila|maleta|bolsa|protector|pegatinas?|skin|vinilo|volante|camara|alfombrilla"
    r"|tapas?|placas?|faceplates?|joystick|grips?|adaptador|memoria|gift|card|suscripcion|plus)\b"
)
# Si aparecen en cualquier parte, se descarta (reacondicionados, importación, otras plataformas...)
_ALWAYS_EXCLUDE = re.compile(
    r"\b(reacondicionad[oa]s?|renovad[oa]s?|refurbished|renewed|seminuev[oa]|segunda mano|usad[oa]s?"
    r"|caja abierta|open box|exposicion|ps ?4|xbox|switch|enhanced|portal|vr ?2|psvr"
    r"|ksa|nordic|ee ?\.? ?uu|usa|japon|japan|importacion|import)\b"
)
_PRO = re.compile(r"\bpro\b")
_DIGITAL = re.compile(r"\bdigital\b")
_STANDARD = re.compile(r"\b(estandar|standard|lector|disco|blu-?ray)\b")


def is_ps5_console(title: str, price: float | None = None, min_console_price: float | None = None) -> bool:
    t = norm_text(title)
    if not _PS5.search(t) or _ALWAYS_EXCLUDE.search(t):
        return False
    anchor = _ANCHOR.search(t)
    acc = _ACCESSORY.search(t)
    if acc and anchor and acc.start() < anchor.start():
        return False
    if _CONSOLE_EXPLICIT.search(t):
        return True
    # Títulos escuetos tipo "PS5 a 549€": se aceptan solo si el precio es de consola.
    return price is not None and min_console_price is not None and price >= min_console_price and not acc


def classify_model(title: str, price: float | None = None, min_console_price: float | None = None,
                   extra_text: str = "") -> str | None:
    """Devuelve 'estandar' | 'digital' | 'pro' o None si no es una consola PS5 nueva."""
    if not is_ps5_console(title, price, min_console_price):
        return None
    t = norm_text(title)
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
