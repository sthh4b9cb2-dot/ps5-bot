"""Carga y validación de config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .textutil import norm_text, tokens_start_with

MODELOS = ("estandar", "digital", "pro", "xbox_x", "xbox_x_digital", "xbox_s", "xbox_s_1tb")
MODELO_NOMBRE = {"estandar": "PS5 (con lector)", "digital": "PS5 Digital", "pro": "PS5 Pro",
                 "xbox_x": "Xbox Series X", "xbox_x_digital": "Xbox Series X Digital",
                 "xbox_s": "Xbox Series S 512 GB", "xbox_s_1tb": "Xbox Series S 1 TB"}


@dataclass
class Retailer:
    key: str
    nombre: str
    vendedores: list[str]
    dominios: list[str]
    chollometro: list[str]
    amazon_merchant_id: str | None = None

    def is_own_seller(self, seller: str | None) -> bool:
        if not seller:
            return False
        return any(tokens_start_with(seller, alias) for alias in self.vendedores + [self.nombre])


@dataclass
class Producto:
    url: str
    tienda: str | None = None
    modelo: str | None = None
    nombre: str | None = None


@dataclass
class Config:
    pvp: dict[str, float]
    modelos: list[str]
    margen_euros: float
    precio_minimo_ratio: float
    vendedor_no_confirmado: str  # "avisar" | "ignorar"
    renotificar_horas: float
    intervalo_minutos: float
    tiendas: dict[str, Retailer]
    chollometro_activo: bool
    chollometro_feeds: list[str]
    chollometro_max_horas: float
    web_activo: bool
    web_intervalo_minutos: float
    web_pausa_segundos: float
    productos: list[Producto]
    user_agent: str
    reac_activo: bool = True
    reac_max_ratio: float = 1.0
    reac_min_ratio: float = 0.3
    path: Path | None = None
    extra: dict = field(default_factory=dict)

    # --- helpers ------------------------------------------------------
    def retailer_for_url(self, url: str) -> Retailer | None:
        host = (urlparse(url).hostname or "").lower()
        for r in self.tiendas.values():
            for d in r.dominios:
                d = d.lower()
                if host == d or host.endswith("." + d):
                    return r
        return None

    def retailer_for_merchant(self, merchant: str | None) -> Retailer | None:
        """Nombre de comercio de Chollometro -> tienda permitida (coincidencia exacta)."""
        m = norm_text(merchant)
        if not m:
            return None
        for r in self.tiendas.values():
            if any(norm_text(n) == m for n in r.chollometro):
                return r
        return None


DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def load_config(path: str | os.PathLike) -> Config:
    path = Path(path)
    with path.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    pvp = {k: float(v) for k, v in (raw.get("pvp") or {}).items()}
    modelos = [m for m in (raw.get("modelos") or list(pvp))]
    for m in modelos:
        if m not in MODELOS:
            raise ValueError(f"config: modelo desconocido '{m}' (usa {', '.join(MODELOS)})")
        if m not in pvp:
            raise ValueError(f"config: falta pvp.{m}")

    tiendas = {}
    for key, t in (raw.get("tiendas") or {}).items():
        t = t or {}
        tiendas[key] = Retailer(
            key=key,
            nombre=t.get("nombre", key),
            vendedores=list(t.get("vendedores") or []),
            dominios=list(t.get("dominios") or []),
            chollometro=list(t.get("chollometro") or [t.get("nombre", key)]),
            amazon_merchant_id=t.get("amazon_merchant_id"),
        )
    if not tiendas:
        raise ValueError("config: no hay ninguna tienda en 'tiendas'")

    cm = raw.get("chollometro") or {}
    web = raw.get("web") or {}
    productos = []
    for p in web.get("productos") or []:
        if isinstance(p, str):
            p = {"url": p}
        if p.get("modelo") and p["modelo"] not in MODELOS:
            raise ValueError(f"config: modelo desconocido en {p['url']}")
        productos.append(Producto(url=p["url"], tienda=p.get("tienda"), modelo=p.get("modelo"), nombre=p.get("nombre")))

    vnc = str(raw.get("vendedor_no_confirmado", "avisar")).lower()
    if vnc not in ("avisar", "ignorar"):
        raise ValueError("config: vendedor_no_confirmado debe ser 'avisar' o 'ignorar'")

    return Config(
        pvp=pvp,
        modelos=modelos,
        margen_euros=float(raw.get("margen_euros", 0)),
        precio_minimo_ratio=float(raw.get("precio_minimo_ratio", 0.5)),
        vendedor_no_confirmado=vnc,
        renotificar_horas=float(raw.get("renotificar_horas", 12)),
        intervalo_minutos=float(raw.get("intervalo_minutos", 5)),
        tiendas=tiendas,
        chollometro_activo=bool(cm.get("activo", True)),
        chollometro_feeds=list(cm.get("feeds") or ["https://www.chollometro.com/rss/nuevos"]),
        chollometro_max_horas=float(cm.get("max_antiguedad_horas", 24)),
        web_activo=bool(web.get("activo", True)),
        web_intervalo_minutos=float(web.get("intervalo_minutos", 10)),
        web_pausa_segundos=float(web.get("pausa_entre_peticiones_segundos", 4)),
        productos=productos,
        user_agent=raw.get("user_agent") or DEFAULT_UA,
        reac_activo=bool((raw.get("reacondicionados") or {}).get("activo", False)),
        reac_max_ratio=float((raw.get("reacondicionados") or {}).get("precio_max_ratio", 1.0)),
        reac_min_ratio=float((raw.get("reacondicionados") or {}).get("precio_minimo_ratio", 0.3)),
        path=path,
        extra=raw,
    )
