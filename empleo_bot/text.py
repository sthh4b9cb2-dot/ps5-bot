"""Utilidades de texto para comparar ofertas sin tildes ni mayúsculas."""
from __future__ import annotations

import html
import re
import unicodedata

from bs4 import BeautifulSoup


def _fold_char(c: str) -> str:
    d = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
    return d.lower() if len(d) == 1 else c.lower()


def squash(s: str | None) -> str:
    """Espacios simples, sin cambiar nada más."""
    return re.sub(r"\s+", " ", s or "").strip()


def fold(s: str | None) -> str:
    """Minúsculas y sin tildes, carácter a carácter: fold(squash(x)) tiene la misma longitud que
    squash(x), así que una posición encontrada en el texto plegado vale para el original."""
    return "".join(_fold_char(c) for c in squash(s))


def simple(s: str | None) -> str:
    """Solo letras y números en minúscula y sin tildes ("Pull&Bear" -> "pull bear")."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", fold(s))).strip()


def html_to_text(raw: str | None) -> str:
    """HTML (o texto con entidades) -> texto plano con saltos de línea razonables."""
    if not raw:
        return ""
    if "<" not in raw:
        return html.unescape(raw).strip()
    soup = BeautifulSoup(raw, "lxml")
    for br in soup.find_all(["br", "p", "li", "div"]):
        br.insert_after("\n")
    text = soup.get_text("")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", text)).strip()


def keyword_regex(words: list[str]) -> re.Pattern | None:
    """Lista de palabras/frases -> regex sobre texto `simple`. Un * final acepta cualquier terminación."""
    parts = []
    for w in words:
        w = str(w).strip()
        star = w.endswith("*")
        w = simple(w.rstrip("*"))
        if not w:
            continue
        parts.append(re.escape(w) + (r"\w*" if star else r"\b"))
    if not parts:
        return None
    # las más largas primero, para que la coincidencia sea la frase completa
    parts.sort(key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(parts) + ")")


def snippet(original: str, start: int, end: int, margin: int = 45) -> str:
    """Trozo de `original` (ya pasado por squash) alrededor de [start, end)."""
    a, b = max(0, start - margin), min(len(original), end + margin)
    # no cortar palabras
    while a > 0 and original[a - 1].isalnum():
        a -= 1
    while b < len(original) and original[b].isalnum():
        b += 1
    return ("…" if a > 0 else "") + original[a:b].strip() + ("…" if b < len(original) else "")
