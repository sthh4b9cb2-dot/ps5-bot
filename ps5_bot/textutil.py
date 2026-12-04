"""Utilidades de texto: normalización, precios y detección del vendedor."""
from __future__ import annotations

import re
import unicodedata


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_text(s: str | None) -> str:
    """Minúsculas, sin tildes ni símbolos ®/™ y con espacios simples."""
    s = strip_accents(s or "").lower().replace("®", " ").replace("™", " ")
    return re.sub(r"\s+", " ", s).strip()


def tokens(s: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", norm_text(s))


def tokens_start_with(candidate: str, alias: str) -> bool:
    """True si las palabras de `candidate` empiezan por las palabras de `alias`.

    "Amazon EU S.a.r.l." empieza por "Amazon"; "GameStop" NO empieza por "GAME".
    """
    c, a = tokens(candidate), tokens(alias)
    return bool(a) and c[: len(a)] == a


def parse_price(value) -> float | None:
    """Convierte '1.299,99 €', '649,99€', '899.99' o 899 en float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).replace("\xa0", " ").replace(" ", " ")
    s = re.sub(r"(?<=\d) (?=\d{3}\b)", "", s)  # "1 299,00" -> "1299,00"
    m = re.search(r"\d[\d.,]*\d|\d", s)
    if not m:
        return None
    num = m.group(0)
    if "," in num and "." in num:
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "," in num:
        parts = num.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            num = num.replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "." in num:
        parts = num.split(".")
        if len(parts) > 2 or len(parts[1]) == 3:  # "1.588" -> 1588
            num = num.replace(".", "")
    try:
        return float(num)
    except ValueError:
        return None


def format_eur(value: float | None) -> str:
    if value is None:
        return "?"
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


# --- Vendedor -------------------------------------------------------------

_SELLER_RE = re.compile(
    r"(?:"
    r"(?:vendido|vendida)\s+y\s+enviad[oa]\s+por"
    r"|enviad[oa]\s+y\s+vendid[oa]\s+por"
    r"|(?:vendido|vendida|comercializad[oa])\s+por"
    r"|\bvendedor\s*:"
    r"|\bsold\s+by"
    r")\s*:?\s*(?P<s>[^\n.,;:()!|<>\"]{1,60})",
    re.IGNORECASE,
)

THIRD_PARTY_RE = re.compile(
    r"\b(marketplace|vendedor(?:es)?\s+extern[oa]s?|vendedor(?:es)?\s+asociad[oa]s?"
    r"|vendedor(?:es)?\s+profesional(?:es)?|vendedor(?:es)?\s+partner|de\s+terceros"
    r"|un\s+tercero|third[\s-]party)\b",
    re.IGNORECASE,
)


def seller_candidates(text: str | None) -> list[str]:
    """Extrae los nombres que siguen a 'vendido por', 'vendido y enviado por', etc."""
    if not text:
        return []
    out = []
    for m in _SELLER_RE.finditer(text):
        cand = re.split(r"\s+(?:y|e|a través|mediante|desde|con)\s+", m.group("s").strip(), maxsplit=1)[0]
        cand = cand.strip(" -–—*'’")
        if cand:
            out.append(cand)
    return out
