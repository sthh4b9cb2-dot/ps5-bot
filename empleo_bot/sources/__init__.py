"""Fuentes de ofertas.

Cada módulo expone `search(ctx) -> list[Job]` y, si la fuente solo da un extracto en el listado,
`load_detail(job, ctx) -> bool` para leer la oferta completa (solo se llama con las que están en la zona).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import requests

from ps5_bot.fetch import Fetcher

from ..config import Config

log = logging.getLogger(__name__)


@dataclass
class Context:
    cfg: Config
    fetcher: Fetcher                 # páginas web: respeta robots.txt, espacia peticiones y detecta bloqueos
    http: requests.Session           # APIs oficiales (Adzuna, InfoJobs, Jooble)
    report: list | None = None       # --check: (fuente, url, estado, detalle)
    env: dict = field(default_factory=dict)

    def redact(self, text: str) -> str:
        """Quita las claves de un texto (los errores de red pueden incluir la URL con la clave)."""
        for v in self.env.values():
            if v and len(v) >= 6:
                text = text.replace(v, "***")
        return text

    def note(self, source: str, url: str, state: str, detail: str = "") -> None:
        url, detail = self.redact(url), self.redact(detail)
        if state not in ("ok", "sin_claves"):
            log.warning("%s: %s %s", url, state, detail)
        if self.report is not None:
            self.report.append((source, url, state, detail))


def parse_date(value) -> date | None:
    """'04/12/2026', '2026-12-04', '2026-12-04T10:00:00Z' -> date."""
    if not value:
        return None
    s = str(value).strip()
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    try:
        if m:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def http_session(user_agent: str = "empleo-finde-bot/1.0") -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": user_agent, "Accept": "application/json"})
    return s
