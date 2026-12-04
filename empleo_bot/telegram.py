"""Telegram: enviar avisos y responder a los comandos del chat."""
from __future__ import annotations

import html
import logging
import time
from datetime import datetime

import requests

from .config import Config
from .matching import FINDE, Evaluation
from .models import Job
from .state import State

log = logging.getLogger(__name__)

HELP = (
    "👋 <b>Bot de trabajos de fin de semana</b>\n\n"
    "Reviso portales de empleo y te aviso cuando sale un trabajo de <b>sábados y domingos</b> cerca de casa.\n\n"
    "🟢 = está claro que es solo fin de semana\n"
    "🟡 = habla de fines de semana, pero revisa el horario\n\n"
    "<b>Comandos</b>\n"
    "/buscar – buscar ahora\n"
    "/ultimas – las últimas ofertas que te he enviado\n"
    "/criterios – qué busco y en qué webs\n"
    "/pausa – dejar de avisar (p. ej. en exámenes)\n"
    "/reanudar – volver a avisar\n"
    "/id – ver el id de este chat"
)


def e(s) -> str:
    return html.escape(str(s or ""), quote=False)


class Telegram:
    def __init__(self, token: str, chat_id: str | None, api_base: str = "https://api.telegram.org"):
        self.token, self.chat_id, self.api_base = token, (str(chat_id) if chat_id else None), api_base.rstrip("/")

    def call(self, method: str, timeout: float = 20, **payload) -> dict | None:
        try:
            r = requests.post(f"{self.api_base}/bot{self.token}/{method}", json=payload, timeout=timeout)
        except requests.RequestException as ex:
            log.error("Telegram %s: error de red (%s)", method, type(ex).__name__)
            return None
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code != 200 or not data.get("ok"):
            log.error("Telegram %s respondió %s: %s", method, r.status_code, str(data.get("description") or r.text)[:200])
            return None
        return data

    def send(self, text: str, chat_id: str | None = None, silent: bool = False) -> bool:
        chat = chat_id or self.chat_id
        if not chat:
            log.error("Falta el chat de Telegram (EMPLEO_TELEGRAM_CHAT_ID)")
            return False
        return self.call("sendMessage", chat_id=chat, text=text[:4096], parse_mode="HTML",
                         link_preview_options={"is_disabled": True}, disable_notification=silent) is not None

    def updates(self, offset: int = 0, timeout: int = 0) -> list[dict]:
        """Mensajes nuevos (espera hasta `timeout` segundos si no hay ninguno)."""
        try:
            r = requests.post(f"{self.api_base}/bot{self.token}/getUpdates", timeout=timeout + 15,
                              json={"offset": offset, "timeout": timeout, "allowed_updates": ["message"]})
            data = r.json()
        except (requests.RequestException, ValueError) as ex:
            log.warning("Telegram getUpdates: %s", type(ex).__name__)
            time.sleep(min(timeout, 10))      # sin red: no reintentar en bucle
            return []
        if not data.get("ok"):
            log.warning("Telegram getUpdates: %s", str(data.get("description"))[:200])
            time.sleep(min(timeout, 10))
            return []
        return data.get("result") or []


# ─── Formato de los avisos ───────────────────────────────────────────────────

def format_job(job: Job, ev: Evaluation) -> str:
    sch, place = ev.schedule, ev.place
    head = "🟢 <b>Solo fin de semana</b>" if sch and sch.level == FINDE else "🟡 <b>Fin de semana · revisa el horario</b>"
    lines = [head, "", f"<b>{e(job.title)}</b>"]
    if job.company:
        lines.append(f"🏢 {e(job.company)}")
    if place:
        if place.kind == "municipio":
            where = f"📍 {e(place.name)}" + (f" (a unos {place.km:g} km)" if place.km else "")
            if place.note:
                where += f" · {e(place.note)}" + (f"; la oferta pone «{e(job.location)}»" if job.location else "")
        elif place.kind == "remoto":
            where = "📍 Teletrabajo"
        else:
            where = f"📍 {e(place.name)} (sin municipio concreto: mira dónde es)"
        lines.append(where)
    if job.salary:
        lines.append(f"💶 {e(job.salary)}")
    if job.tags:
        lines.append(f"📄 {e(' · '.join(job.tags))}")
    when = f"Publicada el {job.published:%d/%m/%Y} · " if job.published else ""
    lines.append(f"🗓 {when}{e(job.source_name)}")
    if sch and sch.evidence:
        lines += ["", f"🕒 «{e(sch.evidence[:300])}»"]
    if sch and sch.warnings:
        lines.append(f"⚠️ Ojo: {e('; '.join(sch.warnings))}")
    if ev.profile:
        lines += ["", "⭐ <b>Encaja contigo</b>"] + [f"• {e(p)}" for p in ev.profile]
    lines += ["", f'<a href="{html.escape(job.url, quote=True)}">👉 Ver la oferta</a>']
    return "\n".join(lines)


def format_criteria(cfg: Config, sources_status: list[str], paused: bool) -> str:
    near = sorted((t for t in cfg.towns if t.km <= cfg.max_km), key=lambda t: t.km)
    zone = ", ".join(t.name for t in near[:8]) + ("…" if len(near) > 8 else "")
    lines = ["🔎 <b>Lo que busco</b>", ""]
    lines.append("• <b>Horario</b>: solo sábados y domingos (🟢)" +
                 (" y ofertas que hablan de fines de semana sin dejarlo claro (🟡)" if cfg.accept_probable else ""))
    lines.append(f"• <b>Zona</b>: hasta {cfg.max_km:g} km de {e(cfg.base)} ({e(zone)})" +
                 (", ofertas sin municipio concreto" if cfg.accept_generic else "") +
                 (" y teletrabajo" if cfg.accept_remote else ""))
    if cfg.exclude is not None:
        words = cfg.extra.get("excluir") or []
        lines.append(f"• <b>Descarto</b>: {e(', '.join(str(w).rstrip('*') for w in words[:10]))}…")
    lines.append("• <b>Fuentes</b>: " + e(", ".join(sources_status)))
    lines.append(f"• <b>Revisión</b>: cada {cfg.interval_minutes:g} min si el bot está en marcha continua")
    if paused:
        lines += ["", "⏸ Ahora mismo estoy en pausa: /reanudar para volver a avisar."]
    lines += ["", "Para cambiar algo, edita empleo.yaml."]
    return "\n".join(lines)


def format_recent(state: State, n: int = 5) -> str:
    sent = state.sent[-n:]
    if not sent:
        return "Todavía no te he enviado ninguna oferta."
    lines = [f"🗂 <b>Últimas {len(sent)} ofertas enviadas</b>", ""]
    for s in reversed(sent):
        day = datetime.fromtimestamp(s.get("ts", 0)).strftime("%d/%m")
        icon = "🟢" if s.get("level") == FINDE else "🟡"
        lines.append(f'{icon} <a href="{html.escape(s.get("url", ""), quote=True)}">{e(s.get("title"))}</a>'
                     f" — {e(s.get('place') or '')} ({day})")
    return "\n".join(lines)


# ─── Comandos ────────────────────────────────────────────────────────────────

def handle_updates(tg: Telegram, state: State, cfg: Config, updates: list[dict],
                   sources_status: list[str]) -> bool:
    """Procesa los mensajes recibidos. Devuelve True si han pedido /buscar."""
    search = False
    for u in updates:
        state.tg_offset = max(state.tg_offset, int(u.get("update_id", 0)) + 1)
        msg = u.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not chat or not text.startswith("/"):
            continue
        if tg.chat_id and chat != tg.chat_id:
            log.info("Mensaje de un chat no autorizado (%s): ignorado", chat)
            continue
        cmd = text.split()[0].split("@")[0].lower()
        if cmd in ("/start", "/ayuda", "/help"):
            tg.send(HELP, chat)
        elif cmd == "/id":
            tg.send(f"El id de este chat es <code>{e(chat)}</code>", chat)
        elif cmd == "/buscar":
            if state.paused:
                tg.send("⏸ Estoy en pausa. Escribe /reanudar y vuelvo a buscar.", chat)
            else:
                tg.send("🔎 Buscando ofertas nuevas…", chat, silent=True)
                search = True
        elif cmd == "/ultimas":
            tg.send(format_recent(state), chat)
        elif cmd == "/criterios":
            tg.send(format_criteria(cfg, sources_status, state.paused), chat)
        elif cmd == "/pausa":
            state.paused = True
            tg.send("⏸ Vale, dejo de avisarte. Cuando quieras, escribe /reanudar.", chat)
        elif cmd == "/reanudar":
            state.paused = False
            tg.send("▶️ ¡Vuelvo a buscar! Te aviso en cuanto salga algo.", chat)
            search = True
        else:
            tg.send("No conozco ese comando. Escribe /ayuda para ver la lista.", chat)
    return search
