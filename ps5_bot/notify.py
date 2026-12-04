"""Envío de notificaciones al móvil: Telegram y/o ntfy."""
from __future__ import annotations

import html
import logging
import os

import requests

from .config import MODELO_NOMBRE, Config
from .models import DESCONOCIDO, TIENDA, Offer
from .textutil import format_eur

log = logging.getLogger(__name__)


class Notifier:
    name = "base"

    def send(self, title: str, body: str, url: str | None = None, urgent: bool = True) -> bool:
        raise NotImplementedError


class TelegramNotifier(Notifier):
    name = "telegram"

    def __init__(self, token: str, chat_id: str, api_base: str = "https://api.telegram.org"):
        self.token, self.chat_id, self.api_base = token, chat_id, api_base.rstrip("/")

    def send(self, title, body, url=None, urgent=True):
        text = f"<b>{html.escape(title)}</b>\n\n{html.escape(body)}"
        if url:
            text += f'\n\n<a href="{html.escape(url, quote=True)}">👉 Abrir oferta</a>'
        try:
            r = requests.post(f"{self.api_base}/bot{self.token}/sendMessage", timeout=20, json={
                "chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                "disable_notification": not urgent,
            })
            if r.status_code != 200:
                log.error("Telegram respondió %s: %s", r.status_code, r.text[:200])
                return False
            return True
        except requests.RequestException as e:
            log.error("Error enviando a Telegram: %s", e)
            return False


class NtfyNotifier(Notifier):
    name = "ntfy"

    def __init__(self, topic: str, server: str = "https://ntfy.sh", token: str | None = None):
        self.topic, self.server, self.token = topic, server.rstrip("/"), token

    def send(self, title, body, url=None, urgent=True):
        payload = {"topic": self.topic, "title": title, "message": body,
                   "priority": 5 if urgent else 3, "tags": ["video_game"]}
        if url:
            payload["click"] = url
            payload["actions"] = [{"action": "view", "label": "Abrir oferta", "url": url}]
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            r = requests.post(self.server, json=payload, headers=headers, timeout=20)
            if r.status_code >= 300:
                log.error("ntfy respondió %s: %s", r.status_code, r.text[:200])
                return False
            return True
        except requests.RequestException as e:
            log.error("Error enviando a ntfy: %s", e)
            return False


def notifiers_from_env() -> list[Notifier]:
    out: list[Notifier] = []
    tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if tok and chat:
        out.append(TelegramNotifier(tok, chat))
    topic = os.getenv("NTFY_TOPIC")
    if topic:
        out.append(NtfyNotifier(topic, os.getenv("NTFY_SERVER") or "https://ntfy.sh", os.getenv("NTFY_TOKEN") or None))
    return out


def format_offer(o: Offer, cfg: Config) -> tuple[str, str]:
    modelo = MODELO_NOMBRE.get(o.model or "", "Consola")
    tienda = o.retailer_name or "?"
    reac = o.condition == "reacondicionado"
    title = f"{'♻️' if reac else '🎮'} {modelo}{' REACONDICIONADA' if reac else ''} a {format_eur(o.price)} en {tienda}"
    lines = [o.title, ""]
    pvp = cfg.pvp.get(o.model or "")
    lines.append(f"💶 Precio: {format_eur(o.price)} (PVP {'de la nueva ' if reac else ''}{format_eur(pvp)})")
    if reac:
        lines.append("♻️ Reacondicionada: no es nueva, revisa grado y garantía")
    if o.seller_status == TIENDA:
        lines.append(f"🏪 Vendido por: {o.seller or tienda} ✅")
    elif o.seller_status == DESCONOCIDO:
        lines.append(f"⚠️ No se ha podido confirmar que lo venda {tienda} directamente: revisa el vendedor antes de pagar")
    lines.append("📦 RESERVA disponible" if o.preorder else "📦 Disponible")
    lines.append("🔎 Fuente: " + ("ficha de la tienda" if o.source == "web" else "Chollometro"))
    return title, "\n".join(lines)


def send_all(notifiers: list[Notifier], title: str, body: str, url: str | None, urgent: bool = True) -> bool:
    if not notifiers:
        log.warning("No hay notificaciones configuradas (TELEGRAM_* o NTFY_TOPIC). Aviso solo por consola:")
        print(f"\n=== {title} ===\n{body}\n{url or ''}\n", flush=True)
        return True
    results = [n.send(title, body, url, urgent) for n in notifiers]
    return any(results)
