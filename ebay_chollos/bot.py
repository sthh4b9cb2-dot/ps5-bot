#!/usr/bin/env python3
"""Bot de chollos de eBay España → Telegram, para comprar a mano y revender.

Vigila anuncios nuevos de precio fijo en eBay.es con la Browse API oficial,
estima a cuánto se podría revender cada artículo, calcula el margen neto y
avisa por Telegram solo cuando el margen supera el mínimo configurado.

NO compra nada: solo avisa.

Uso:
    python bot.py                    bucle continuo
    python bot.py --una-vez          un solo ciclo
    python bot.py --simular          no envía a Telegram: imprime las alertas
    python bot.py --prueba-telegram  envía un mensaje de prueba y sale

Solo usa la biblioteca estándar de Python 3.10+.
"""
from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import html
import http.client
import json
import logging
import math
import os
import random
import re
import signal
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

__version__ = "1.0.0"

log = logging.getLogger("chollos")

EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
EBAY_SCOPE = "https://api.ebay.com/oauth/api_scope"
TELEGRAM_API = "https://api.telegram.org"

LIMITE_DIARIO_EBAY = 5000          # cuota por defecto de la Browse API (llamadas/día)
MAX_POR_PAGINA = 200               # máximo de resultados por llamada a item_summary/search
MAX_CAPTION = 1024                 # límite de Telegram para el pie de una foto
CONDICION_PARA_PIEZAS = "7000"     # "Para piezas o no funciona"
USER_AGENT = f"chollos-ebay-bot/{__version__} (python-urllib)"

DIR_BOT = Path(__file__).resolve().parent


# =============================================================================
# Configuración
# =============================================================================

DEFAULTS: dict[str, Any] = {
    "ebay": {
        "client_id": "",
        "client_secret": "",
        "marketplace": "EBAY_ES",
        "pais_entrega": "ES",
        "codigo_postal": "",
    },
    "telegram": {
        "token": "",
        "chat_id": "",
    },
    "general": {
        "intervalo_minutos": 5,
        "max_alertas_por_ciclo": 10,
        "anuncios_por_busqueda": 50,
        "anuncios_estimacion": 200,
        "cache_reventa_horas": 6,
        "dias_recordar_vistos": 14,
        "archivo_vistos": "vistos.json",
        "archivo_cache": "cache_reventa.json",
    },
    "por_defecto": {
        "margen_min_eur": 20,
        "margen_min_pct": 15,
        "comision_venta_pct": 13,
        "envio_venta_eur": 5,
        "min_valoraciones": 10,
        "min_positivo_pct": 97,
        "percentil": 40,
        "min_muestras": 8,
        "pais_articulo": "",
    },
    "palabras_excluidas": [],
    "busquedas": [],
}

# Claves propias de una búsqueda (además de cualquier clave de "por_defecto").
CLAVES_BUSQUEDA = {
    "nombre", "consulta", "estado", "precio_min", "precio_max",
    "palabras_obligatorias", "palabras_excluidas", "precio_reventa",
    "categoria", "activa",
}

ESTADOS = {
    "nuevo": "NEW", "new": "NEW",
    "usado": "USED", "used": "USED",
}
NOMBRE_ESTADO = {"NEW": "Nuevo", "USED": "Usado"}


class ConfigError(Exception):
    """Error al leer o validar config.json."""


def cargar_config(ruta: Path) -> dict[str, Any]:
    """Lee config.json y lo combina con los valores por defecto."""
    if not ruta.exists():
        ejemplo = ruta.with_name("config.example.json")
        consejo = (f"Copia {ejemplo.name} a {ruta.name} y rellena tus claves:\n"
                   f"    cp {ejemplo} {ruta}") if ejemplo.exists() else ""
        raise ConfigError(f"No encuentro {ruta}. {consejo}".strip())
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{ruta.name} no es un JSON válido (línea {e.lineno}, columna {e.colno}): "
                          f"{e.msg}. Revisa comas, comillas y llaves; JSON no admite comentarios "
                          f"(usa claves que empiecen por \"_\" si quieres anotar algo).") from None
    except OSError as e:
        raise ConfigError(f"No puedo leer {ruta}: {e}") from None
    if not isinstance(datos, dict):
        raise ConfigError(f"{ruta.name} debe contener un objeto JSON {{ ... }}")
    return combinar_con_defaults(datos)


def combinar_con_defaults(datos: dict[str, Any]) -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    for clave, defecto in DEFAULTS.items():
        valor = datos.get(clave)
        if isinstance(defecto, dict):
            cfg[clave] = {**defecto, **valor} if isinstance(valor, dict) else (
                dict(defecto) if valor is None else valor)
        else:
            cfg[clave] = defecto if valor is None else valor
    for clave, valor in datos.items():  # conserva claves desconocidas para avisar de ellas
        cfg.setdefault(clave, valor)
    return cfg


def _es_numero(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _es_placeholder(v: Any) -> bool:
    return isinstance(v, str) and v.strip().upper().startswith("TU_")


def _avisar_desconocidas(dic: dict, conocidas: set[str], donde: str, avisos: list[str]) -> None:
    for clave in dic:
        if clave.startswith("_") or clave in conocidas:
            continue
        parecida = difflib.get_close_matches(clave, sorted(conocidas), n=1)
        sugerencia = f" ¿Querías decir «{parecida[0]}»?" if parecida else ""
        avisos.append(f"clave desconocida «{clave}» en {donde}; se ignora.{sugerencia}")


def _validar_lista_palabras(valor: Any, donde: str, errores: list[str], permitir_texto: bool) -> None:
    if permitir_texto and isinstance(valor, str):
        return
    if not isinstance(valor, list) or not all(isinstance(p, str) for p in valor):
        errores.append(f"{donde} debe ser una lista de textos, por ejemplo [\"roto\", \"para piezas\"]")


def validar_config(cfg: dict[str, Any], necesita_ebay: bool = True,
                   necesita_telegram: bool = True) -> tuple[list[str], list[str]]:
    """Devuelve (errores, avisos). Los errores impiden arrancar."""
    errores: list[str] = []
    avisos: list[str] = []

    _avisar_desconocidas(cfg, set(DEFAULTS), "la raíz de config.json", avisos)
    for seccion in ("ebay", "telegram", "general", "por_defecto"):
        if not isinstance(cfg.get(seccion), dict):
            errores.append(f"«{seccion}» debe ser un objeto {{ ... }}")
            return errores, avisos
        _avisar_desconocidas(cfg[seccion], set(DEFAULTS[seccion]), f"«{seccion}»", avisos)

    def requerido(seccion: str, clave: str) -> None:
        valor = cfg[seccion].get(clave)
        if valor is None or (isinstance(valor, str) and not valor.strip()):
            errores.append(f"falta {seccion}.{clave}")
        elif _es_placeholder(valor):
            errores.append(f"{seccion}.{clave} sigue con el valor de ejemplo ({valor!r}); pon el tuyo")
        elif not isinstance(valor, (str, int)) or isinstance(valor, bool):
            errores.append(f"{seccion}.{clave} debe ser un texto")

    if necesita_ebay:
        requerido("ebay", "client_id")
        requerido("ebay", "client_secret")
        for clave in ("marketplace", "pais_entrega", "codigo_postal"):
            if not isinstance(cfg["ebay"].get(clave), str):
                errores.append(f"ebay.{clave} debe ser un texto")
        pais = cfg["ebay"].get("pais_entrega")
        if isinstance(pais, str) and pais and not re.fullmatch(r"[A-Za-z]{2}", pais):
            errores.append(f"ebay.pais_entrega debe ser un código de país de 2 letras (p. ej. \"ES\"), no {pais!r}")
    if necesita_telegram:
        requerido("telegram", "token")
        requerido("telegram", "chat_id")

    def numero(valor: Any, donde: str, minimo: float | None = None, maximo: float | None = None,
               entero: bool = False, estricto: bool = False) -> None:
        if not _es_numero(valor) or (entero and not float(valor).is_integer()):
            tipo = "un número entero" if entero else "un número"
            errores.append(f"{donde} debe ser {tipo}, no {valor!r}")
            return
        if minimo is not None and (valor <= minimo if estricto else valor < minimo):
            errores.append(f"{donde} debe ser {'mayor que' if estricto else 'como mínimo'} {minimo:g} (vale {valor!r})")
        if maximo is not None and valor > maximo:
            errores.append(f"{donde} debe ser como máximo {maximo:g} (vale {valor!r})")

    g = cfg["general"]
    numero(g.get("intervalo_minutos"), "general.intervalo_minutos", 0, estricto=True)
    numero(g.get("max_alertas_por_ciclo"), "general.max_alertas_por_ciclo", 1, entero=True)
    numero(g.get("anuncios_por_busqueda"), "general.anuncios_por_busqueda", 1, MAX_POR_PAGINA, entero=True)
    numero(g.get("anuncios_estimacion"), "general.anuncios_estimacion", 1, 1000, entero=True)
    numero(g.get("cache_reventa_horas"), "general.cache_reventa_horas", 0)
    numero(g.get("dias_recordar_vistos"), "general.dias_recordar_vistos", 0, estricto=True)
    for clave in ("archivo_vistos", "archivo_cache"):
        if not isinstance(g.get(clave), str) or not g.get(clave).strip():
            errores.append(f"general.{clave} debe ser una ruta de archivo")

    def validar_parametros(dic: dict, prefijo: str) -> None:
        if "margen_min_eur" in dic:
            numero(dic["margen_min_eur"], f"{prefijo}margen_min_eur")
        if "margen_min_pct" in dic:
            numero(dic["margen_min_pct"], f"{prefijo}margen_min_pct")
        if "comision_venta_pct" in dic:
            numero(dic["comision_venta_pct"], f"{prefijo}comision_venta_pct", 0, 100)
        if "envio_venta_eur" in dic:
            numero(dic["envio_venta_eur"], f"{prefijo}envio_venta_eur", 0)
        if "min_valoraciones" in dic:
            numero(dic["min_valoraciones"], f"{prefijo}min_valoraciones", 0, entero=True)
        if "min_positivo_pct" in dic:
            numero(dic["min_positivo_pct"], f"{prefijo}min_positivo_pct", 0, 100)
        if "percentil" in dic:
            numero(dic["percentil"], f"{prefijo}percentil", 0, 100)
        if "min_muestras" in dic:
            numero(dic["min_muestras"], f"{prefijo}min_muestras", 1, entero=True)
        if "pais_articulo" in dic:
            pais = dic["pais_articulo"]
            if pais is not None and not (isinstance(pais, str) and re.fullmatch(r"([A-Za-z]{2})?", pais)):
                errores.append(f"{prefijo}pais_articulo debe ser un código de país de 2 letras "
                               f"(p. ej. \"ES\") o \"\" para no filtrar, no {pais!r}")

    validar_parametros(cfg["por_defecto"], "por_defecto.")
    _validar_lista_palabras(cfg.get("palabras_excluidas"), "palabras_excluidas", errores, False)

    busquedas = cfg.get("busquedas")
    if not isinstance(busquedas, list) or not busquedas:
        errores.append("«busquedas» debe ser una lista con al menos una búsqueda")
        return errores, avisos

    conocidas = CLAVES_BUSQUEDA | set(DEFAULTS["por_defecto"])
    nombres: set[str] = set()
    activas = 0
    for i, b in enumerate(busquedas):
        if not isinstance(b, dict):
            errores.append(f"busquedas[{i}] debe ser un objeto {{ ... }}")
            continue
        nombre = b.get("nombre")
        donde = f"busquedas[{i}]" + (f" («{nombre}»)" if isinstance(nombre, str) and nombre else "")
        _avisar_desconocidas(b, conocidas, donde, avisos)
        if not isinstance(nombre, str) or not nombre.strip():
            errores.append(f"{donde}: falta «nombre»")
        elif nombre in nombres:
            errores.append(f"{donde}: hay otra búsqueda con el mismo nombre")
        else:
            nombres.add(nombre)
        if not isinstance(b.get("consulta"), str) or not b["consulta"].strip():
            errores.append(f"{donde}: falta «consulta» (el texto que se busca en eBay)")
        estado = b.get("estado")
        if estado is not None and (not isinstance(estado, str) or estado.strip().lower() not in ESTADOS):
            errores.append(f"{donde}: «estado» debe ser \"nuevo\" o \"usado\" (o NEW/USED), no {estado!r}")
        for clave in ("precio_min", "precio_max"):
            if b.get(clave) is not None:
                numero(b[clave], f"{donde}: {clave}", 0)
        pmin, pmax = b.get("precio_min"), b.get("precio_max")
        if _es_numero(pmin) and _es_numero(pmax) and pmin > pmax:
            errores.append(f"{donde}: precio_min ({pmin:g}) es mayor que precio_max ({pmax:g})")
        if b.get("precio_reventa") is not None:
            numero(b["precio_reventa"], f"{donde}: precio_reventa", 0, estricto=True)
        if "palabras_obligatorias" in b:
            _validar_lista_palabras(b["palabras_obligatorias"], f"{donde}: palabras_obligatorias", errores, True)
        if "palabras_excluidas" in b:
            _validar_lista_palabras(b["palabras_excluidas"], f"{donde}: palabras_excluidas", errores, False)
        if b.get("categoria") is not None and not isinstance(b["categoria"], (str, int)):
            errores.append(f"{donde}: «categoria» debe ser un id de categoría de eBay (texto o número)")
        if "activa" in b and not isinstance(b["activa"], bool):
            errores.append(f"{donde}: «activa» debe ser true o false")
        validar_parametros(b, f"{donde}: ")
        if b.get("activa", True) is not False:
            activas += 1
    if not errores and activas == 0:
        errores.append("todas las búsquedas tienen \"activa\": false; activa al menos una")
    return errores, avisos


# =============================================================================
# Texto y formato
# =============================================================================

def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes y con la puntuación convertida en espacios.

    >>> normalizar("¡Réplica NO-Funciona!")
    'replica no funciona'
    """
    texto = unicodedata.normalize("NFKD", texto.casefold())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", texto).split())


def contiene(texto_norm: str, frase_norm: str) -> bool:
    """¿Aparece la frase como palabra(s) completa(s)? ("bloqueado" no casa con "desbloqueado")."""
    return bool(frase_norm) and f" {frase_norm} " in f" {texto_norm} "


def preparar_obligatorias(valor: Any) -> list[list[str]]:
    """["ps5|playstation 5", "slim"] → [["ps5", "playstation 5"], ["slim"]]."""
    if isinstance(valor, str):
        valor = [valor]
    grupos = []
    for entrada in valor or []:
        alternativas = [normalizar(a) for a in entrada.split("|")]
        alternativas = [a for a in alternativas if a]
        if alternativas:
            grupos.append(alternativas)
    return grupos


def preparar_excluidas(*listas: Any) -> list[str]:
    vistas: dict[str, None] = {}
    for lista in listas:
        for palabra in lista or []:
            n = normalizar(palabra)
            if n:
                vistas.setdefault(n, None)
    return list(vistas)


def formatear_eur(valor: float, signo: bool = False) -> str:
    """85.5 → '85,50 €'; 1234.5 → '1.234,50 €'; con signo: '+36,50 €'."""
    valor = round(valor, 2) + 0.0  # + 0.0 evita "-0,00"
    cuerpo = f"{abs(valor):,.2f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    prefijo = "-" if valor < 0 else ("+" if signo else "")
    return f"{prefijo}{cuerpo} €"


def formatear_pct(valor: float, decimales: int = 0, signo: bool = False) -> str:
    """41.2 → '+41 %'; 99.25 (1 decimal) → '99,2 %'; 100.0 → '100 %'."""
    valor = round(valor, decimales) + 0.0
    cuerpo = f"{abs(valor):.{decimales}f}".replace(".", ",")
    if "," in cuerpo:
        cuerpo = cuerpo.rstrip("0").rstrip(",")
    prefijo = "-" if valor < 0 else ("+" if signo else "")
    return f"{prefijo}{cuerpo} %"


def _num_api(valor: float) -> str:
    """Número para la API de eBay: 150 → '150', 99.5 → '99.5'."""
    return f"{valor:.2f}".rstrip("0").rstrip(".")


def _num_corto(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def _plural(n: int, palabra: str) -> str:
    return f"{n} {palabra}" if n == 1 else f"{n} {palabra}s"


# =============================================================================
# Modelo
# =============================================================================

@dataclass
class Busqueda:
    nombre: str
    consulta: str
    estado: str | None              # "NEW", "USED" o None (sin filtro)
    precio_min: float | None
    precio_max: float | None
    obligatorias: list[list[str]]
    excluidas: list[str]             # globales + propias, ya normalizadas
    precio_reventa: float | None
    categoria: str | None
    pais_articulo: str
    margen_min_eur: float
    margen_min_pct: float
    comision_venta_pct: float
    envio_venta_eur: float
    min_valoraciones: int
    min_positivo_pct: float
    percentil: float
    min_muestras: int


def construir_busquedas(cfg: dict[str, Any]) -> list[Busqueda]:
    """Convierte la config (ya validada) en búsquedas con los valores por defecto aplicados."""
    resultado = []
    defectos = cfg["por_defecto"]
    for b in cfg["busquedas"]:
        if b.get("activa", True) is False:
            continue
        p = {**defectos, **{k: v for k, v in b.items() if k in defectos}}
        estado = b.get("estado")
        resultado.append(Busqueda(
            nombre=b["nombre"].strip(),
            consulta=b["consulta"].strip(),
            estado=ESTADOS[estado.strip().lower()] if estado else None,
            precio_min=b.get("precio_min"),
            precio_max=b.get("precio_max"),
            obligatorias=preparar_obligatorias(b.get("palabras_obligatorias")),
            excluidas=preparar_excluidas(cfg.get("palabras_excluidas"), b.get("palabras_excluidas")),
            precio_reventa=b.get("precio_reventa"),
            categoria=str(b["categoria"]) if b.get("categoria") is not None else None,
            pais_articulo=(p.get("pais_articulo") or "").upper(),
            margen_min_eur=float(p["margen_min_eur"]),
            margen_min_pct=float(p["margen_min_pct"]),
            comision_venta_pct=float(p["comision_venta_pct"]),
            envio_venta_eur=float(p["envio_venta_eur"]),
            min_valoraciones=int(p["min_valoraciones"]),
            min_positivo_pct=float(p["min_positivo_pct"]),
            percentil=float(p["percentil"]),
            min_muestras=int(p["min_muestras"]),
        ))
    return resultado


@dataclass
class Anuncio:
    id: str
    titulo: str
    precio: float
    envio: float | None              # None = el anuncio no indica envío ("envío no incluido")
    url: str
    imagen: str | None
    estado: str
    estado_id: str
    pais: str
    valoraciones: int | None
    positivo_pct: float | None

    @property
    def envio_incluido(self) -> bool:
        return self.envio is not None

    @property
    def total(self) -> float:
        return round(self.precio + (self.envio or 0.0), 2)


def _importe_eur(obj: Any) -> float | None:
    """{"value": "85.00", "currency": "EUR"} → 85.0. Devuelve None si falta o no está en euros."""
    if not isinstance(obj, dict):
        return None
    if (obj.get("currency") or "EUR") != "EUR":
        return None
    try:
        valor = float(obj.get("value"))
    except (TypeError, ValueError):
        return None
    return valor if math.isfinite(valor) and valor >= 0 else None


def parsear_anuncio(item: dict[str, Any]) -> Anuncio | None:
    """Normaliza un itemSummary de la Browse API. Devuelve None si no se puede usar."""
    item_id = item.get("itemId")
    titulo = item.get("title")
    if not item_id or not titulo:
        log.debug("Anuncio sin id o sin título; se ignora")
        return None
    precio = _importe_eur(item.get("price"))
    if precio is None:
        log.debug("Anuncio %s sin precio en EUR (%s); se ignora", item_id, item.get("price"))
        return None

    envios = [c for c in (_importe_eur(o.get("shippingCost"))
                          for o in item.get("shippingOptions") or [] if isinstance(o, dict))
              if c is not None]
    envio = min(envios) if envios else None

    imagen = (item.get("image") or {}).get("imageUrl")
    if not imagen:
        miniaturas = item.get("thumbnailImages") or []
        imagen = miniaturas[0].get("imageUrl") if miniaturas and isinstance(miniaturas[0], dict) else None

    vendedor = item.get("seller") or {}
    try:
        valoraciones = int(vendedor["feedbackScore"])
    except (KeyError, TypeError, ValueError):
        valoraciones = None
    try:
        positivo = float(vendedor["feedbackPercentage"])
    except (KeyError, TypeError, ValueError):
        positivo = None

    url = item.get("itemWebUrl") or ""
    if not url and item.get("legacyItemId"):
        url = f"https://www.ebay.es/itm/{item['legacyItemId']}"

    return Anuncio(
        id=str(item_id),
        titulo=" ".join(str(titulo).split()),
        precio=precio,
        envio=envio,
        url=url,
        imagen=imagen or None,
        estado=item.get("condition") or "",
        estado_id=str(item.get("conditionId") or ""),
        pais=((item.get("itemLocation") or {}).get("country") or "").upper(),
        valoraciones=valoraciones,
        positivo_pct=positivo,
    )


# =============================================================================
# Filtros, percentil y margen
# =============================================================================

def motivo_palabras(titulo: str, busqueda: Busqueda) -> str | None:
    """Motivo de descarte por palabras, o None si el título pasa el filtro."""
    t = normalizar(titulo)
    for palabra in busqueda.excluidas:
        if contiene(t, palabra):
            return f"palabra excluida «{palabra}»"
    for grupo in busqueda.obligatorias:
        if not any(contiene(t, alt) for alt in grupo):
            return f"falta palabra obligatoria «{'|'.join(grupo)}»"
    return None


def motivo_vendedor(anuncio: Anuncio, busqueda: Busqueda) -> str | None:
    """Sin datos del vendedor se trata como 0 valoraciones / 0 % (prudente)."""
    valoraciones = anuncio.valoraciones or 0
    positivo = anuncio.positivo_pct or 0.0
    if valoraciones < busqueda.min_valoraciones:
        return f"vendedor con {valoraciones} valoraciones (mínimo {busqueda.min_valoraciones})"
    if positivo < busqueda.min_positivo_pct:
        return f"vendedor con {_num_corto(positivo)} % positivo (mínimo {_num_corto(busqueda.min_positivo_pct)} %)"
    return None


def motivo_descarte(anuncio: Anuncio, busqueda: Busqueda) -> tuple[str, str] | None:
    """(categoría, detalle) del descarte, o None si el anuncio es candidato."""
    if anuncio.estado_id == CONDICION_PARA_PIEZAS:
        return "para piezas", "estado «para piezas o no funciona»"
    motivo = motivo_palabras(anuncio.titulo, busqueda)
    if motivo:
        categoria = "palabra excluida" if motivo.startswith("palabra") else "sin palabra obligatoria"
        return categoria, motivo
    motivo = motivo_vendedor(anuncio, busqueda)
    if motivo:
        return "vendedor", motivo
    return None


def percentil(valores: list[float], p: float) -> float:
    """Percentil con interpolación lineal (el mismo método que numpy por defecto)."""
    if not valores:
        raise ValueError("no hay valores para calcular el percentil")
    ordenados = sorted(valores)
    k = (len(ordenados) - 1) * p / 100.0
    inferior = math.floor(k)
    superior = min(inferior + 1, len(ordenados) - 1)
    return ordenados[inferior] + (ordenados[superior] - ordenados[inferior]) * (k - inferior)


def calcular_margen(total_compra: float, precio_reventa: float, comision_venta_pct: float,
                    envio_venta_eur: float) -> tuple[float, float, float]:
    """Devuelve (venta_neta, margen, margen_pct).

    venta_neta = precio_reventa × (1 − comision_venta_pct/100) − envio_venta_eur
    margen     = venta_neta − total_compra
    margen_pct = margen / total_compra × 100
    """
    venta_neta = round(precio_reventa * (1 - comision_venta_pct / 100.0) - envio_venta_eur, 2)
    margen = round(venta_neta - total_compra, 2)
    margen_pct = margen / total_compra * 100.0 if total_compra > 0 else 0.0
    return venta_neta, margen, margen_pct


def es_chollo(margen: float, margen_pct: float, busqueda: Busqueda) -> bool:
    return margen >= busqueda.margen_min_eur and margen_pct >= busqueda.margen_min_pct


@dataclass
class Estimacion:
    precio: float | None
    fuente: str                      # "manual" o "auto"
    muestras: int = 0
    percentil: float = 0.0
    creada: float = 0.0


@dataclass
class Alerta:
    busqueda: Busqueda
    anuncio: Anuncio
    estimacion: Estimacion
    venta_neta: float
    margen: float
    margen_pct: float


def formatear_alerta(alerta: Alerta) -> str:
    """Texto HTML de la alerta para Telegram."""
    a, b, est = alerta.anuncio, alerta.busqueda, alerta.estimacion
    esc = html.escape
    lineas = [f"🔥 <b>Chollo: {esc(b.nombre, quote=False)}</b>", esc(a.titulo, quote=False)]

    if a.envio is None:
        lineas.append(f"💶 {formatear_eur(a.precio)} + ⚠️ envío no incluido")
    elif a.envio == 0:
        lineas.append(f"💶 {formatear_eur(a.precio)} + envío gratis = {formatear_eur(a.total)}")
    else:
        lineas.append(f"💶 {formatear_eur(a.precio)} + {formatear_eur(a.envio)} envío = {formatear_eur(a.total)}")

    if est.fuente == "manual":
        lineas.append(f"📈 Reventa estimada: {formatear_eur(est.precio)} (manual)")
    else:
        lineas.append(f"📈 Reventa estimada: {formatear_eur(est.precio)} "
                      f"(auto, p{_num_corto(est.percentil)} de {est.muestras} anuncios)")

    lineas.append(f"✅ Margen neto: {formatear_eur(alerta.margen, signo=True)} "
                  f"({formatear_pct(alerta.margen_pct, signo=True)})")

    detalles = [a.estado or NOMBRE_ESTADO.get(b.estado or "", "")]
    if a.pais:
        detalles.append(a.pais)
    if a.positivo_pct is not None and a.valoraciones is not None:
        detalles.append(f"Vendedor {formatear_pct(a.positivo_pct, decimales=1)} ({a.valoraciones})")
    lineas.append("📦 " + " · ".join(esc(d, quote=False) for d in detalles if d))

    if a.url:
        lineas.append(f'<a href="{esc(a.url, quote=True)}">Ver en eBay</a>')
    return "\n".join(lineas)


def html_a_texto(texto_html: str) -> str:
    """Versión de consola de un mensaje HTML de Telegram (para --simular)."""
    texto = re.sub(r'<a href="([^"]*)">([^<]*)</a>', lambda m: f"🔗 {m.group(2)}: {m.group(1)}", texto_html)
    return html.unescape(re.sub(r"<[^>]+>", "", texto))


# =============================================================================
# HTTP
# =============================================================================

class HttpError(Exception):
    def __init__(self, estado: int | None, cuerpo: str, peticion: str):
        self.estado = estado
        self.cuerpo = cuerpo
        self.peticion = peticion
        detalle = f"HTTP {estado}" if estado else "error de red"
        super().__init__(f"{peticion}: {detalle}: {cuerpo[:500]}")


class Http:
    """Peticiones JSON con urllib, reintentos y backoff ante 429/5xx y fallos de red."""

    def __init__(self, timeout: float = 30, reintentos: int = 4, espera_base: float = 2.0,
                 espera_max: float = 120.0, dormir: Callable[[float], None] = time.sleep,
                 abrir: Callable[..., Any] = urllib.request.urlopen):
        self.timeout = timeout
        self.reintentos = reintentos
        self.espera_base = espera_base
        self.espera_max = espera_max
        self.dormir = dormir
        self.abrir = abrir

    def pedir(self, metodo: str, url: str, cabeceras: dict[str, str] | None = None,
             cuerpo: bytes | None = None, nombre: str = "petición") -> Any:
        """Hace la petición y devuelve el JSON. Lanza HttpError si no lo consigue.

        `nombre` identifica la petición en los logs (nunca se registra la URL, que en
        Telegram contiene el token).
        """
        cabeceras = {"User-Agent": USER_AGENT, "Accept": "application/json", **(cabeceras or {})}
        for intento in range(self.reintentos + 1):
            ultimo = intento == self.reintentos
            peticion = urllib.request.Request(url, data=cuerpo, headers=cabeceras, method=metodo)
            try:
                with self.abrir(peticion, timeout=self.timeout) as resp:
                    datos = resp.read()
                try:
                    return json.loads(datos.decode("utf-8")) if datos else {}
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise HttpError(200, f"la respuesta no es JSON: {datos[:300]!r}", nombre) from None
            except urllib.error.HTTPError as e:
                texto = _leer_cuerpo(e)
                reintentable = e.code == 429 or 500 <= e.code < 600
                if not reintentable or ultimo:
                    log.error("%s → HTTP %s: %s", nombre, e.code, texto[:1000] or "(sin cuerpo)")
                    raise HttpError(e.code, texto, nombre) from None
                log.warning("%s → HTTP %s: %s", nombre, e.code, texto[:500] or "(sin cuerpo)")
                espera = self._espera(intento, e.headers.get("Retry-After") if e.headers else None, texto)
            except (OSError, http.client.HTTPException) as e:  # URLError, timeouts, conexión cortada
                motivo = getattr(e, "reason", None) or e
                if ultimo:
                    log.error("%s → error de red: %s", nombre, motivo)
                    raise HttpError(None, str(motivo), nombre) from None
                log.warning("%s → error de red: %s", nombre, motivo)
                espera = self._espera(intento, None, "")
            log.info("Reintento %d de %d en %.0f s…", intento + 1, self.reintentos, espera)
            self.dormir(espera)
        raise AssertionError("inalcanzable")

    def _espera(self, intento: int, retry_after: str | None, cuerpo: str) -> float:
        segundos: float | None = None
        if retry_after:
            try:
                segundos = float(retry_after)
            except ValueError:
                segundos = None
        if segundos is None and cuerpo:
            try:  # Telegram: {"parameters": {"retry_after": 12}}
                segundos = float(json.loads(cuerpo)["parameters"]["retry_after"])
            except (ValueError, KeyError, TypeError):
                segundos = None
        if segundos is None:
            segundos = self.espera_base * (2 ** intento) + random.uniform(0, 1)
        return max(0.0, min(segundos, self.espera_max))


def _leer_cuerpo(e: urllib.error.HTTPError) -> str:
    try:
        return e.read().decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001 - el cuerpo es solo informativo
        return ""


# =============================================================================
# eBay
# =============================================================================

class EbayAuthError(Exception):
    """Las credenciales de eBay no son válidas (no tiene sentido reintentar)."""


class Ebay:
    """Cliente mínimo de la Browse API (OAuth client credentials + item_summary/search)."""

    def __init__(self, client_id: str, client_secret: str, http: Http, marketplace: str = "EBAY_ES",
                 pais_entrega: str = "ES", codigo_postal: str = "", reloj: Callable[[], float] = time.time):
        self.client_id = str(client_id).strip()
        self.client_secret = str(client_secret).strip()
        self.http = http
        self.marketplace = marketplace
        self.pais_entrega = pais_entrega.upper()
        self.codigo_postal = codigo_postal.strip()
        self.reloj = reloj
        self._token: str | None = None
        self._caduca = 0.0
        self.llamadas = 0

    def token(self) -> str:
        """Token de aplicación, cacheado hasta 2 minutos antes de que caduque."""
        if self._token and self.reloj() < self._caduca:
            return self._token
        credenciales = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        cuerpo = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": EBAY_SCOPE}).encode()
        try:
            datos = self.http.pedir("POST", EBAY_TOKEN_URL, {
                "Authorization": f"Basic {credenciales}",
                "Content-Type": "application/x-www-form-urlencoded",
            }, cuerpo, nombre="eBay OAuth (token)")
        except HttpError as e:
            if e.estado in (400, 401):
                raise EbayAuthError(
                    "eBay rechaza las credenciales. Revisa ebay.client_id (App ID) y ebay.client_secret "
                    "(Cert ID): deben ser del keyset de Production, no del de Sandbox.") from None
            raise
        token = datos.get("access_token") if isinstance(datos, dict) else None
        if not token:
            raise HttpError(200, f"respuesta sin access_token: {str(datos)[:300]}", "eBay OAuth (token)")
        self._token = token
        self._caduca = self.reloj() + max(60, int(datos.get("expires_in") or 7200) - 120)
        log.debug("Nuevo token de eBay (caduca en %s s)", datos.get("expires_in"))
        return token

    def _cabeceras(self) -> dict[str, str]:
        cabeceras = {
            "Authorization": f"Bearer {self.token()}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            "Accept-Language": "es-ES",
        }
        if self.pais_entrega and self.codigo_postal:
            # Necesario para que eBay calcule los envíos "calculados" a tu código postal.
            cabeceras["X-EBAY-C-ENDUSERCTX"] = "contextualLocation=" + urllib.parse.quote(
                f"country={self.pais_entrega},zip={self.codigo_postal}", safe="")
        return cabeceras

    def _pagina(self, parametros: dict[str, Any], nombre: str) -> dict[str, Any]:
        url = f"{EBAY_SEARCH_URL}?{urllib.parse.urlencode(parametros)}"
        for intento in range(2):
            self.llamadas += 1
            try:
                datos = self.http.pedir("GET", url, self._cabeceras(), nombre=nombre)
                break
            except HttpError as e:
                if e.estado == 401 and intento == 0:  # token revocado o caducado antes de tiempo
                    log.info("eBay devolvió 401; pido un token nuevo y reintento")
                    self._token = None
                    continue
                raise
        if not isinstance(datos, dict):
            raise HttpError(200, f"respuesta inesperada: {str(datos)[:300]}", nombre)
        for aviso in datos.get("warnings") or []:
            log.warning("eBay avisa en %s: %s", nombre, aviso.get("message") or aviso)
        return datos

    def buscar(self, consulta: str, filtro: str, limite: int, orden: str | None = None,
               categoria: str | None = None, nombre: str = "eBay búsqueda") -> list[dict[str, Any]]:
        """Devuelve hasta `limite` itemSummaries, paginando de 200 en 200."""
        resultados: list[dict[str, Any]] = []
        offset = 0
        while len(resultados) < limite:
            tam = min(MAX_POR_PAGINA, limite - len(resultados))
            parametros: dict[str, Any] = {"q": consulta, "filter": filtro, "limit": tam}
            if offset:
                parametros["offset"] = offset
            if orden:
                parametros["sort"] = orden
            if categoria:
                parametros["category_ids"] = categoria
            datos = self._pagina(parametros, nombre)
            items = [i for i in datos.get("itemSummaries") or [] if isinstance(i, dict)]
            resultados.extend(items)
            offset += tam
            try:
                total = int(datos.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
            if len(items) < tam or offset >= total:
                break
        return resultados[:limite]


def construir_filtro(busqueda: Busqueda, pais_entrega: str = "", con_precio_max: bool = True) -> str:
    """Filtro de la Browse API, p. ej.:
    buyingOptions:{FIXED_PRICE},price:[150..300],priceCurrency:EUR,conditions:{USED}
    """
    partes = ["buyingOptions:{FIXED_PRICE}"]
    minimo = _num_api(busqueda.precio_min) if busqueda.precio_min is not None else ""
    maximo = _num_api(busqueda.precio_max) if con_precio_max and busqueda.precio_max is not None else ""
    if minimo or maximo:
        # Documentado: [10..50], solo mínimo [10], solo máximo [..50]. Requiere priceCurrency.
        rango = f"{minimo}..{maximo}" if maximo else minimo
        partes += [f"price:[{rango}]", "priceCurrency:EUR"]
    if busqueda.estado:
        partes.append(f"conditions:{{{busqueda.estado}}}")
    if busqueda.pais_articulo:
        partes.append(f"itemLocationCountry:{busqueda.pais_articulo}")
    if pais_entrega:
        partes.append(f"deliveryCountry:{pais_entrega.upper()}")
    return ",".join(partes)


# =============================================================================
# Persistencia: vistos.json y caché de precios de reventa
# =============================================================================

def _leer_json(ruta: Path, descripcion: str) -> Any:
    if not ruta.exists():
        return None
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("No puedo leer %s (%s): %s. Empiezo con uno vacío.", descripcion, ruta, e)
        return None


def _guardar_json(ruta: Path, datos: Any) -> None:
    """Escritura atómica: si el proceso muere a mitad, el archivo anterior sigue intacto."""
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temporal, ruta)


class Vistos:
    """IDs de anuncios ya avisados, con la hora del aviso. Se olvidan pasados N días."""

    def __init__(self, ruta: Path | None, dias: float, reloj: Callable[[], float] = time.time,
                 persistir: bool = True):
        self.ruta = ruta
        self.dias = dias
        self.reloj = reloj
        self.persistir = persistir      # False en --simular: se lee el archivo pero no se modifica
        self.ids: dict[str, float] = {}
        if ruta is not None:
            datos = _leer_json(ruta, "la lista de anuncios vistos")
            if isinstance(datos, dict):
                self.ids = {str(k): float(v) for k, v in datos.items() if _es_numero(v)}

    def __contains__(self, item_id: str) -> bool:
        return item_id in self.ids

    def __len__(self) -> int:
        return len(self.ids)

    def marcar(self, item_id: str) -> None:
        self.ids[item_id] = self.reloj()

    def purgar(self) -> int:
        limite = self.reloj() - self.dias * 86400
        viejos = [k for k, t in self.ids.items() if t < limite]
        for k in viejos:
            del self.ids[k]
        return len(viejos)

    def guardar(self) -> None:
        if self.ruta is None or not self.persistir:
            return
        try:
            _guardar_json(self.ruta, {k: int(t) for k, t in self.ids.items()})
        except OSError as e:
            log.error("No puedo guardar %s: %s", self.ruta, e)


class CacheReventa:
    """Precios de reventa automáticos, para no repetir la consulta cada ciclo."""

    def __init__(self, ruta: Path | None, horas: float, reloj: Callable[[], float] = time.time):
        self.ruta = ruta
        self.segundos = horas * 3600
        self.reloj = reloj
        self.datos: dict[str, dict[str, Any]] = {}
        if ruta is not None:
            datos = _leer_json(ruta, "la caché de precios de reventa")
            if isinstance(datos, dict):
                self.datos = {k: v for k, v in datos.items() if isinstance(v, dict)}

    def obtener(self, clave: str) -> Estimacion | None:
        d = self.datos.get(clave)
        if not d:
            return None
        try:
            est = Estimacion(precio=d["precio"], fuente="auto", muestras=int(d["muestras"]),
                             percentil=float(d["percentil"]), creada=float(d["creada"]))
        except (KeyError, TypeError, ValueError):
            return None
        return est if self.reloj() - est.creada < self.segundos else None

    def guardar(self, clave: str, est: Estimacion) -> None:
        self.datos[clave] = {"precio": est.precio, "muestras": est.muestras,
                             "percentil": est.percentil, "creada": est.creada}
        limite = self.reloj() - self.segundos
        self.datos = {k: v for k, v in self.datos.items() if float(v.get("creada", 0)) >= limite}
        if self.ruta is not None:
            try:
                _guardar_json(self.ruta, self.datos)
            except OSError as e:
                log.error("No puedo guardar %s: %s", self.ruta, e)


def clave_cache(busqueda: Busqueda, filtro: str, max_anuncios: int) -> str:
    """Cambia si cambia cualquier cosa que afecte a la estimación (así la caché nunca queda obsoleta)."""
    huella = json.dumps({
        "q": busqueda.consulta, "filtro": filtro, "categoria": busqueda.categoria,
        "obligatorias": busqueda.obligatorias, "excluidas": busqueda.excluidas,
        "percentil": busqueda.percentil, "max": max_anuncios,
    }, sort_keys=True, ensure_ascii=False)
    return f"{busqueda.nombre}|{hashlib.sha1(huella.encode()).hexdigest()[:12]}"


# =============================================================================
# Telegram
# =============================================================================

class Telegram:
    def __init__(self, token: str, chat_id: str | int, http: Http):
        self.token = str(token).strip()
        self.chat_id = str(chat_id).strip()
        self.http = http

    def _llamar(self, metodo: str, datos: dict[str, Any]) -> dict[str, Any]:
        respuesta = self.http.pedir(
            "POST", f"{TELEGRAM_API}/bot{self.token}/{metodo}",
            {"Content-Type": "application/json"},
            json.dumps({"chat_id": self.chat_id, **datos}).encode("utf-8"),
            nombre=f"Telegram {metodo}")
        if not isinstance(respuesta, dict) or not respuesta.get("ok"):
            raise HttpError(200, json.dumps(respuesta, ensure_ascii=False)[:500], f"Telegram {metodo}")
        return respuesta

    def enviar_mensaje(self, texto: str) -> bool:
        try:
            self._llamar("sendMessage", {"text": texto, "parse_mode": "HTML"})
            return True
        except HttpError as e:
            log.error("No se pudo enviar el mensaje a Telegram: %s", e)
            return False

    def enviar_alerta(self, texto: str, imagen: str | None) -> bool:
        """sendPhoto con el texto como pie; si falla (o no hay foto), sendMessage."""
        if imagen and len(texto) <= MAX_CAPTION:
            try:
                self._llamar("sendPhoto", {"photo": imagen, "caption": texto, "parse_mode": "HTML"})
                return True
            except HttpError as e:
                log.warning("sendPhoto falló (%s); envío la alerta sin foto", e)
        return self.enviar_mensaje(texto)


# =============================================================================
# El bot
# =============================================================================

class Bot:
    def __init__(self, busquedas: list[Busqueda], ebay: Ebay, general: dict[str, Any],
                 vistos: Vistos, cache: CacheReventa, telegram: Telegram | None = None,
                 simular: bool = False, salida: Callable[[str], None] = print):
        self.busquedas = busquedas
        self.ebay = ebay
        self.general = general
        self.vistos = vistos
        self.cache = cache
        self.telegram = telegram
        self.simular = simular
        self.salida = salida

    # --- un ciclo completo ---------------------------------------------------

    def ciclo(self) -> list[Alerta]:
        """Revisa todas las búsquedas y envía (o imprime) las alertas. Devuelve las enviadas."""
        inicio = time.monotonic()
        llamadas_antes = self.ebay.llamadas
        olvidados = self.vistos.purgar()
        if olvidados:
            log.debug("Olvidados %d anuncios vistos hace más de %s días", olvidados, self.general["dias_recordar_vistos"])
            self.vistos.guardar()

        mejores: dict[str, Alerta] = {}
        fallidas = 0
        for busqueda in self.busquedas:
            try:
                alertas = self.procesar_busqueda(busqueda)
            except EbayAuthError:
                raise
            except HttpError as e:
                fallidas += 1
                log.error("«%s»: la búsqueda falló, sigo con las demás (%s)", busqueda.nombre, e)
                continue
            except Exception:  # noqa: BLE001 - un fallo en una búsqueda no debe tumbar el bot
                fallidas += 1
                log.exception("«%s»: error inesperado, sigo con las demás", busqueda.nombre)
                continue
            for alerta in alertas:  # el mismo anuncio puede salir en dos búsquedas
                previa = mejores.get(alerta.anuncio.id)
                if previa is None or alerta.margen > previa.margen:
                    mejores[alerta.anuncio.id] = alerta

        candidatas = sorted(mejores.values(), key=lambda a: a.margen, reverse=True)
        limite = int(self.general["max_alertas_por_ciclo"])
        if len(candidatas) > limite:
            log.warning("Hay %d chollos y el límite es %d por ciclo; los demás se avisarán en el "
                        "siguiente ciclo si siguen entre los anuncios más recientes.", len(candidatas), limite)
        enviadas = [a for a in candidatas[:limite] if self.notificar(a)]

        log.info("Ciclo terminado en %.1f s: %s, %s%s, %s a eBay.",
                 time.monotonic() - inicio, _plural(len(self.busquedas), "búsqueda"),
                 _plural(len(enviadas), "alerta"), f", {fallidas} fallidas" if fallidas else "",
                 _plural(self.ebay.llamadas - llamadas_antes, "llamada"))
        return enviadas

    def notificar(self, alerta: Alerta) -> bool:
        texto = formatear_alerta(alerta)
        if self.simular:
            self.salida("\n" + "─" * 60 + "\n" + html_a_texto(texto)
                        + f"\n   (venta neta {formatear_eur(alerta.venta_neta)}; imagen: {alerta.anuncio.imagen or '—'})")
            ok = True
        else:
            ok = self.telegram is not None and self.telegram.enviar_alerta(texto, alerta.anuncio.imagen)
            if ok:
                log.info("Alerta enviada: «%s» %s (margen %s)", alerta.busqueda.nombre,
                         alerta.anuncio.titulo, formatear_eur(alerta.margen, signo=True))
        if ok:
            self.vistos.marcar(alerta.anuncio.id)
            self.vistos.guardar()
        return ok

    # --- una búsqueda --------------------------------------------------------

    def procesar_busqueda(self, b: Busqueda) -> list[Alerta]:
        filtro = construir_filtro(b, self.ebay.pais_entrega)
        log.debug("«%s»: q=%r filter=%s", b.nombre, b.consulta, filtro)
        items = self.ebay.buscar(b.consulta, filtro, int(self.general["anuncios_por_busqueda"]),
                                 orden="newlyListed", categoria=b.categoria, nombre=f"eBay «{b.nombre}»")
        descartes: Counter[str] = Counter()
        candidatos: list[Anuncio] = []
        for item in items:
            anuncio = parsear_anuncio(item)
            if anuncio is None:
                descartes["no válido"] += 1
                continue
            if anuncio.id in self.vistos:
                descartes["ya avisado"] += 1
                continue
            motivo = motivo_descarte(anuncio, b)
            if motivo:
                descartes[motivo[0]] += 1
                log.debug("  ✗ %s — %s", anuncio.titulo, motivo[1])
                continue
            candidatos.append(anuncio)

        resumen = f"«{b.nombre}»: {_plural(len(items), 'anuncio')}, {_plural(len(candidatos), 'candidato')}"
        if not candidatos:
            log.info("%s%s", resumen, _texto_descartes(descartes))
            return []

        est = self.estimar(b)
        if est.precio is None or (est.fuente == "auto" and est.muestras < b.min_muestras):
            log.info("%s; sin estimación fiable de reventa: %d muestras (mínimo %d), no aviso%s",
                     resumen, est.muestras, b.min_muestras, _texto_descartes(descartes))
            return []

        alertas: list[Alerta] = []
        mejor: tuple[float, float] | None = None
        for anuncio in candidatos:
            venta_neta, margen, margen_pct = calcular_margen(
                anuncio.total, est.precio, b.comision_venta_pct, b.envio_venta_eur)
            if mejor is None or margen > mejor[0]:
                mejor = (margen, margen_pct)
            if es_chollo(margen, margen_pct, b):
                alertas.append(Alerta(b, anuncio, est, venta_neta, margen, margen_pct))
            else:
                descartes["margen insuficiente"] += 1
                log.debug("  ✗ %s — total %s, margen %s (%s)", anuncio.titulo, formatear_eur(anuncio.total),
                          formatear_eur(margen, signo=True), formatear_pct(margen_pct, signo=True))

        origen = "manual" if est.fuente == "manual" else f"auto p{_num_corto(est.percentil)} de {est.muestras}"
        log.info("%s, %s · reventa %s (%s) · mejor margen %s (%s)%s",
                 resumen, _plural(len(alertas), "chollo"), formatear_eur(est.precio), origen,
                 formatear_eur(mejor[0], signo=True), formatear_pct(mejor[1], signo=True),
                 _texto_descartes(descartes))
        return alertas

    def estimar(self, b: Busqueda) -> Estimacion:
        """Precio de reventa: el manual de la búsqueda o un percentil de los anuncios activos."""
        if b.precio_reventa is not None:
            return Estimacion(precio=float(b.precio_reventa), fuente="manual")

        maximo = int(self.general["anuncios_estimacion"])
        filtro = construir_filtro(b, self.ebay.pais_entrega, con_precio_max=False)
        clave = clave_cache(b, filtro, maximo)
        est = self.cache.obtener(clave)
        if est is not None:
            return est

        items = self.ebay.buscar(b.consulta, filtro, maximo, categoria=b.categoria,
                                 nombre=f"eBay «{b.nombre}» (estimación)")
        totales = []
        for item in items:
            anuncio = parsear_anuncio(item)
            if anuncio and anuncio.estado_id != CONDICION_PARA_PIEZAS and motivo_palabras(anuncio.titulo, b) is None:
                totales.append(anuncio.total)
        precio = round(percentil(totales, b.percentil), 2) if totales else None
        est = Estimacion(precio=precio, fuente="auto", muestras=len(totales),
                         percentil=b.percentil, creada=self.cache.reloj())
        self.cache.guardar(clave, est)
        log.info("«%s»: reventa estimada %s (p%s de %d anuncios activos válidos de %d); válida %s h",
                 b.nombre, formatear_eur(precio) if precio is not None else "—", _num_corto(b.percentil),
                 len(totales), len(items), _num_corto(self.general["cache_reventa_horas"]))
        return est


def _texto_descartes(descartes: Counter[str]) -> str:
    if not descartes:
        return ""
    return " · descartes: " + ", ".join(f"{n} {motivo}" for motivo, n in descartes.most_common())


# =============================================================================
# Arranque
# =============================================================================

def _ruta(base: Path, valor: str) -> Path:
    ruta = Path(valor).expanduser()
    return ruta if ruta.is_absolute() else base / ruta


def configurar_logging(debug: bool) -> None:
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(errors="replace")  # consolas sin UTF-8 (emojis)
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")


def _al_recibir_sigterm(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt  # systemd stop → misma salida limpia que Ctrl+C


def leer_argumentos(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Avisa por Telegram de chollos en eBay España para comprarlos a mano y revenderlos. "
                    "No compra nada.")
    p.add_argument("--una-vez", action="store_true", help="hace un solo ciclo y termina")
    p.add_argument("--simular", action="store_true",
                   help="no envía nada a Telegram: imprime las alertas en la consola (no guarda vistos.json)")
    p.add_argument("--prueba-telegram", action="store_true", help="envía un mensaje de prueba y sale")
    p.add_argument("--config", default=str(DIR_BOT / "config.json"),
                   help="ruta de config.json (por defecto, junto a bot.py)")
    p.add_argument("--debug", action="store_true", help="muestra el motivo de descarte de cada anuncio")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = leer_argumentos(argv)
    configurar_logging(args.debug)

    ruta_config = Path(args.config).expanduser().resolve()
    try:
        cfg = cargar_config(ruta_config)
    except ConfigError as e:
        log.error("%s", e)
        return 2
    errores, avisos = validar_config(cfg, necesita_ebay=not args.prueba_telegram,
                                     necesita_telegram=args.prueba_telegram or not args.simular)
    for aviso in avisos:
        log.warning("config: %s", aviso)
    if errores:
        log.error("Hay que corregir %s:\n  - %s", ruta_config.name, "\n  - ".join(errores))
        return 2

    http = Http()
    telegram = None
    if args.prueba_telegram or not args.simular:
        telegram = Telegram(cfg["telegram"]["token"], cfg["telegram"]["chat_id"], http)

    if args.prueba_telegram:
        ok = telegram.enviar_mensaje(
            "✅ <b>Bot de chollos de eBay</b>: la conexión con Telegram funciona.\n"
            "Aquí te llegarán las alertas. Recuerda: el bot solo avisa, la compra la decides tú.")
        if ok:
            log.info("Mensaje de prueba enviado. Revisa Telegram.")
        else:
            log.error("No se pudo enviar. Revisa telegram.token y telegram.chat_id, y que hayas "
                      "escrito antes al bot (Telegram no deja que un bot inicie la conversación).")
        return 0 if ok else 1

    base = ruta_config.parent
    general = cfg["general"]
    ebay = Ebay(cfg["ebay"]["client_id"], cfg["ebay"]["client_secret"], http,
                marketplace=cfg["ebay"]["marketplace"], pais_entrega=cfg["ebay"]["pais_entrega"],
                codigo_postal=str(cfg["ebay"]["codigo_postal"]))
    busquedas = construir_busquedas(cfg)
    vistos = Vistos(_ruta(base, general["archivo_vistos"]), general["dias_recordar_vistos"],
                    persistir=not args.simular)
    cache = CacheReventa(_ruta(base, general["archivo_cache"]), general["cache_reventa_horas"])
    bot = Bot(busquedas, ebay, general, vistos, cache, telegram, simular=args.simular)

    signal.signal(signal.SIGTERM, _al_recibir_sigterm)
    intervalo = float(general["intervalo_minutos"])
    llamadas_dia = len(busquedas) * 1440 / intervalo
    log.info("Bot de chollos eBay %s · %s · cada %s min%s · ≈%d llamadas/día a eBay (límite habitual %d)",
             __version__, _plural(len(busquedas), "búsqueda"), _num_corto(intervalo),
             " · MODO SIMULACIÓN" if args.simular else "", llamadas_dia, LIMITE_DIARIO_EBAY)
    if not args.una_vez and llamadas_dia > LIMITE_DIARIO_EBAY * 0.9:
        log.warning("Con %d búsquedas cada %s min te acercas al límite diario de la Browse API; "
                    "sube general.intervalo_minutos o quita búsquedas.", len(busquedas), _num_corto(intervalo))

    try:
        try:
            ebay.token()  # comprueba las credenciales antes de empezar
        except EbayAuthError as e:
            log.error("%s", e)
            return 2
        except HttpError as e:
            if args.una_vez:
                log.error("No se pudo conectar con eBay: %s", e)
                return 1
            log.warning("No se pudo conectar con eBay (%s); lo reintento en cada ciclo", e)

        if args.una_vez:
            bot.ciclo()
            return 0
        while True:
            inicio = time.monotonic()
            try:
                bot.ciclo()
            except EbayAuthError as e:  # en marcha 24/7 no se para: puede ser un fallo pasajero
                log.error("%s Lo reintento en el siguiente ciclo.", e)
            except Exception:  # noqa: BLE001 - el bucle debe sobrevivir a cualquier fallo
                log.exception("Error inesperado en el ciclo; lo reintento en el siguiente")
            espera = max(0.0, intervalo * 60 - (time.monotonic() - inicio))
            log.info("Siguiente revisión a las %s", time.strftime("%H:%M:%S", time.localtime(time.time() + espera)))
            time.sleep(espera)
    except EbayAuthError as e:
        log.error("%s", e)
        return 2
    except KeyboardInterrupt:
        log.info("Detenido. ¡Hasta luego!")
        return 0


if __name__ == "__main__":
    sys.exit(main())
