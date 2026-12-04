"""Cliente HTTP educado: respeta robots.txt, espacia peticiones y detecta bloqueos.

Importante: si una web responde con un captcha o un bloqueo anti-bot, el bot NO
intenta saltárselo; simplemente marca la fuente como bloqueada y sigue.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

log = logging.getLogger(__name__)

_BLOCK_MARKERS = (
    "just a moment", "attention required", "access denied", "captcha", "robot check",
    "are you a robot", "eres un robot", "acceso automatizado", "pardon our interruption",
    "request unsuccessful", "incapsula", "datadome", "px-captcha", "verify you are human",
)


@dataclass
class FetchResult:
    url: str
    status: int | None
    text: str
    state: str          # "ok" | "bloqueado" | "robots" | "no_encontrado" | "error"
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.state == "ok"


def looks_blocked(status: int | None, text: str) -> bool:
    if status in (401, 403, 429, 503):
        return True
    head = text[:20000].lower()
    m = re.search(r"<title[^>]*>(.*?)</title>", head, re.S)
    title = m.group(1) if m else ""
    if any(k in title for k in _BLOCK_MARKERS):
        return True
    # Páginas de desafío: pequeñas y con marcadores; una ficha de producto real pesa mucho más.
    return len(text) < 15000 and any(k in head for k in _BLOCK_MARKERS)


class Fetcher:
    def __init__(self, user_agent: str, timeout: float = 25, min_delay_per_host: float = 4.0):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-ES,es;q=0.9",
        })
        self.user_agent = user_agent
        self.timeout = timeout
        self.min_delay = min_delay_per_host
        self._robots: dict[str, tuple[RobotFileParser | None, float]] = {}
        self._last: dict[str, float] = {}
        # host -> instante hasta el que no volvemos a intentarlo (si nos bloquea, le dejamos en paz)
        self._blocked_until: dict[str, float] = {}

    BLOCK_COOLDOWN = 3600      # tras un bloqueo, 1 h sin volver a consultar esa web
    ROBOTS_TTL = 6 * 3600

    def _is_blocked(self, host: str) -> bool:
        return self._blocked_until.get(host, 0) > time.monotonic()

    def _mark_blocked(self, host: str) -> None:
        self._blocked_until[host] = time.monotonic() + self.BLOCK_COOLDOWN

    # --- robots.txt -------------------------------------------------------
    def _robots_for(self, url: str) -> RobotFileParser | None:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        cached = self._robots.get(base)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        rp = RobotFileParser()
        try:
            self._wait(p.netloc)
            r = self.session.get(base + "/robots.txt", timeout=self.timeout)
            if r.status_code in (401, 403, 429, 503):
                self._mark_blocked(p.netloc)  # anti-bot: ni siquiera deja leer robots.txt
                rp.disallow_all = True
            elif r.status_code >= 400:
                rp.allow_all = True
            else:
                rp.parse(r.text.splitlines())
        except requests.RequestException as e:
            log.debug("robots.txt de %s no disponible (%s)", base, e)
            rp = None                           # sin robots legible: no bloqueamos
        self._robots[base] = (rp, time.monotonic() + (self.BLOCK_COOLDOWN if rp and rp.disallow_all else self.ROBOTS_TTL))
        return rp

    def allowed(self, url: str) -> bool:
        rp = self._robots_for(url)
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    # --- peticiones -------------------------------------------------------
    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            delta = time.monotonic() - last
            if delta < self.min_delay:
                time.sleep(self.min_delay - delta)
        self._last[host] = time.monotonic()

    def get(self, url: str, check_robots: bool = True) -> FetchResult:
        host = urlparse(url).netloc
        if self._is_blocked(host):
            return FetchResult(url, None, "", "bloqueado", "la web está bloqueando las consultas automáticas; se reintentará más tarde")
        if check_robots and not self.allowed(url):
            if self._is_blocked(host):
                return FetchResult(url, None, "", "bloqueado", "la web bloquea las consultas automáticas (robots.txt inaccesible)")
            return FetchResult(url, None, "", "robots", "robots.txt no permite consultar esta URL")
        self._wait(host)
        try:
            r = self.session.get(url, timeout=self.timeout, allow_redirects=True)
        except requests.RequestException as e:
            return FetchResult(url, None, "", "error", str(e)[:200])
        text = r.text or ""
        if r.status_code in (404, 410):
            return FetchResult(url, r.status_code, text, "no_encontrado", "la ficha ya no existe: actualiza la URL")
        if looks_blocked(r.status_code, text):
            self._mark_blocked(host)
            return FetchResult(url, r.status_code, text, "bloqueado", f"la web ha bloqueado la consulta (HTTP {r.status_code})")
        if r.status_code >= 400:
            return FetchResult(url, r.status_code, text, "error", f"HTTP {r.status_code}")
        return FetchResult(url, r.status_code, text, "ok")
