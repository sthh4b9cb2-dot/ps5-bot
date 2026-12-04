"""Reglas que decide si una oferta merece aviso."""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import MODELO_NOMBRE, Config
from .models import DESCONOCIDO, TERCERO, Offer
from .textutil import format_eur


@dataclass
class Decision:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def evaluate(o: Offer, cfg: Config) -> Decision:
    r: list[str] = []
    if o.retailer is None:
        r.append(f"tienda no incluida ({o.retailer_name or 'desconocida'})")
    if o.model is None:
        r.append("no es una consola nueva vigilada (accesorio, juego, reacondicionado o importación)")
    elif o.model not in cfg.modelos or o.model not in cfg.pvp:
        r.append(f"{MODELO_NOMBRE.get(o.model, o.model)} no está en 'modelos'")
    if o.price is None:
        r.append("sin precio")
    elif o.model in cfg.pvp:
        pvp = cfg.pvp[o.model]
        if o.price > pvp + cfg.margen_euros + 1e-9:
            r.append(f"precio {format_eur(o.price)} por encima del PVP {format_eur(pvp)}")
        elif o.price < pvp * cfg.precio_minimo_ratio:
            r.append(f"precio {format_eur(o.price)} sospechosamente bajo")
    if o.available is False:
        r.append("sin stock")
    elif o.available is None and o.source == "web":
        r.append("no se ha podido leer el stock de la ficha")
    if o.seller_status == TERCERO:
        r.append(f"vendido por un tercero ({o.seller or 'marketplace'})")
    elif o.seller_status == DESCONOCIDO and cfg.vendedor_no_confirmado == "ignorar":
        r.append("no se ha podido confirmar que lo venda la tienda")
    return Decision(ok=not r, reasons=r)
