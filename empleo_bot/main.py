"""Bucle principal y línea de comandos del bot de empleo."""
from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ps5_bot.fetch import Fetcher

from .config import Config, load_config
from .matching import FINDE, Evaluation, evaluate
from .models import SOURCE_NAMES, Job
from .sources import Context, adzuna, http_session, infojobs, jooble, randstad, trabajos
from .state import State
from .telegram import HELP, Telegram, format_job, handle_updates
from .text import html_to_text, simple

log = logging.getLogger("empleo_bot")

SOURCES = {"trabajos": trabajos, "randstad": randstad, "adzuna": adzuna, "infojobs": infojobs, "jooble": jooble}
KEYS = {"adzuna": ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"],
        "infojobs": ["INFOJOBS_CLIENT_ID", "INFOJOBS_CLIENT_SECRET"],
        "jooble": ["JOOBLE_API_KEY"]}


def load_dotenv(path: Path) -> None:
    """Lee un .env sencillo (CLAVE=valor) sin dependencias externas."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def telegram_from_env() -> Telegram | None:
    token = os.getenv("EMPLEO_TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("EMPLEO_TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID")
    return Telegram(token, chat) if token else None


def api_env() -> dict:
    return {k: os.getenv(k) for keys in KEYS.values() for k in keys if os.getenv(k)}


def sources_status(cfg: Config, env: dict) -> list[str]:
    out = []
    for name in SOURCES:
        if cfg.source(name) is None:
            continue
        missing = [k for k in KEYS.get(name, []) if not env.get(k)]
        out.append(f"{SOURCE_NAMES[name]} " + ("(sin claves, desactivada)" if missing else "✅"))
    return out


def fingerprint(job: Job, ev: Evaluation) -> str:
    """Para no avisar dos veces de la misma oferta publicada en varias webs."""
    return simple(job.title)[:70] + "|" + simple(ev.place.name if ev.place else "")


def collect(ctx: Context) -> list[Job]:
    jobs: dict[str, Job] = {}
    for name, mod in SOURCES.items():
        if ctx.cfg.source(name) is None:
            continue
        try:
            found = mod.search(ctx)
        except Exception as ex:  # noqa: BLE001 - una fuente rota no debe parar las demás
            log.exception("Error en la fuente %s", name)
            ctx.note(name, name, "error", ctx.redact(str(ex))[:150])
            continue
        log.info("%s: %d ofertas", SOURCE_NAMES[name], len(found))
        for j in found:
            jobs.setdefault(j.key, j)
    return list(jobs.values())


def _load_detail(job: Job, ctx: Context) -> bool:
    """Lee la oferta completa si la fuente lo permite. False si hacía falta y no se ha podido."""
    mod = SOURCES.get(job.source)
    if job.has_detail or not hasattr(mod, "load_detail"):
        return True
    try:
        return bool(mod.load_detail(job, ctx))
    except Exception:  # noqa: BLE001
        log.exception("Error leyendo la ficha %s", job.url)
        return False


@dataclass
class CycleResult:
    reviewed: int = 0
    sent: int = 0
    pending: int = 0


def run_cycle(cfg: Config, state: State, ctx: Context, tg: Telegram | None, dry_run: bool = False,
              today: date | None = None) -> CycleResult:
    today = today or date.today()
    jobs = collect(ctx)
    res = CycleResult(reviewed=len(jobs))
    candidates: list[tuple[Job, Evaluation, str]] = []
    batch: set[str] = set()
    for job in sorted(jobs, key=lambda j: j.published or date.min, reverse=True):
        if state.is_seen(job.key):
            continue
        quick = evaluate(job, cfg, today, quick=True)
        if not quick.ok:
            if not dry_run:
                state.mark_seen(job.key, False, quick.reasons[0])
            continue
        complete = _load_detail(job, ctx)          # solo leemos la ficha de las que están en la zona
        ev = evaluate(job, cfg, today)
        if not ev.ok:
            log.info("Descartada: %s (%s) — %s", job.title[:70], job.location, "; ".join(ev.reasons))
            # si no se pudo leer la ficha, se vuelve a intentar en la próxima revisión
            if not dry_run and complete:
                state.mark_seen(job.key, False, ev.reasons[0])
            continue
        fp = fingerprint(job, ev)
        if state.has_fingerprint(fp) or fp in batch:
            if not dry_run:
                state.mark_seen(job.key, False, "repetida en otra web")
            continue
        batch.add(fp)
        candidates.append((job, ev, fp))

    # Las que mejor encajan primero; las que no quepan llegarán en la siguiente revisión
    candidates.sort(key=lambda c: (c[1].score, c[0].published or date.min), reverse=True)
    for job, ev, fp in candidates[:cfg.max_notifications]:
        text = format_job(job, ev)
        log.info("¡OFERTA! %s (%s) -> %s", job.title, ev.place.name if ev.place else "?", job.url)
        if dry_run or tg is None or not tg.chat_id:
            print("\n" + html_to_text(text.replace("\n", "<br>")) + f"\n{job.url}\n", flush=True)
            ok = True
        else:
            ok = tg.send(text)
        if ok:
            res.sent += 1
            if not dry_run:
                state.add_sent(job.key, fp, {"title": job.title, "url": job.url,
                                             "place": ev.place.name if ev.place else "",
                                             "level": ev.schedule.level if ev.schedule else ""})
    res.pending = max(0, len(candidates) - cfg.max_notifications)
    log.info("Revisión terminada: %d ofertas leídas, %d avisos%s", res.reviewed, res.sent,
             f", {res.pending} para la próxima" if res.pending else "")
    return res


def run_check(cfg: Config, ctx: Context, today: date | None = None, max_details: int = 20) -> None:
    """Diagnóstico: qué fuentes responden y qué haría con cada oferta. No avisa ni guarda nada."""
    today = today or date.today()
    jobs = collect(ctx)
    print("\n== Fuentes ==")
    for src, url, st, detail in ctx.report or []:
        icon = {"ok": "✅", "bloqueado": "⛔", "robots": "🚫", "sin_claves": "🔑"}.get(st, "⚠️")
        print(f"{icon} [{SOURCE_NAMES.get(src, src)}] {st:<10} {url}" + (f"  — {detail}" if detail else ""))

    print(f"\n== Ofertas ({len(jobs)}) ==")
    in_zone, details = [], 0
    for job in jobs:
        q = evaluate(job, cfg, today, quick=True)
        if not q.ok:
            continue
        if details < max_details and not job.has_detail and hasattr(SOURCES.get(job.source), "load_detail"):
            _load_detail(job, ctx)
            details += 1
        in_zone.append((job, evaluate(job, cfg, today)))
    in_zone.sort(key=lambda x: (x[1].ok, x[1].score), reverse=True)
    for job, ev in in_zone:
        level = ev.schedule.level if ev.schedule else "-"
        mark = ("🟢 AVISARÍA" if level == FINDE else "🟡 AVISARÍA") if ev.ok else "·  descarta"
        print(f"{mark} | {job.source_name:<12} | {(ev.place.name if ev.place else '?')[:24]:<24} | {job.title[:70]}")
        if ev.ok and ev.schedule and ev.schedule.evidence:
            print(f"      🕒 {ev.schedule.evidence[:120]}")
        if not ev.ok:
            print("      motivo: " + "; ".join(ev.reasons))
        print(f"      {job.url}")
    outside = len(jobs) - len(in_zone)
    print(f"\n{outside} ofertas más quedan fuera de la zona o excluidas por el título.")
    if not in_zone:
        print("(ninguna oferta en tu zona ahora mismo)")


def process_commands(tg: Telegram | None, state: State, cfg: Config, status: list[str], timeout: int = 0) -> bool:
    if tg is None:
        return False
    return handle_updates(tg, state, cfg, tg.updates(state.tg_offset, timeout), status)


def report_search(tg: Telegram | None, res: CycleResult) -> None:
    if tg is None or not tg.chat_id:
        return
    if res.sent:
        msg = f"✅ Listo: {res.sent} oferta(s) nueva(s)" + (f", y {res.pending} más en la próxima revisión." if res.pending else ".")
    else:
        msg = f"✅ Búsqueda terminada: nada nuevo por ahora ({res.reviewed} ofertas revisadas)."
    tg.send(msg, silent=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="empleo_bot",
                                 description="Avisos por Telegram de trabajos de fin de semana cerca de casa.")
    ap.add_argument("--config", default=os.getenv("EMPLEO_BOT_CONFIG", "empleo.yaml"))
    ap.add_argument("--state", default=os.getenv("EMPLEO_BOT_STATE", "empleo_state.json"))
    ap.add_argument("--loop", action="store_true", help="funcionar sin parar (y responder al momento a los comandos)")
    ap.add_argument("--dry-run", action="store_true", help="mostrar los avisos en pantalla sin enviarlos ni guardar nada")
    ap.add_argument("--check", action="store_true", help="diagnóstico de fuentes y filtros, sin avisar")
    ap.add_argument("--test-notify", action="store_true", help="enviar un mensaje de prueba a Telegram")
    ap.add_argument("--chat-id", action="store_true", help="mostrar el id de los chats que han escrito al bot")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    load_dotenv(Path(".env"))

    cfg = load_config(args.config)
    tg = telegram_from_env()
    env = api_env()
    status = sources_status(cfg, env)

    if args.chat_id:
        if tg is None:
            print("Falta EMPLEO_TELEGRAM_TOKEN (el token que te dio @BotFather).")
            return 1
        chats = {}
        for u in tg.updates(0, 0):
            chat = (u.get("message") or {}).get("chat") or {}
            if chat.get("id"):
                chats[chat["id"]] = chat.get("first_name") or chat.get("title") or chat.get("username") or ""
        if not chats:
            print("Nadie ha escrito todavía al bot. Ábrelo en Telegram, envíale /start y vuelve a ejecutar esto.")
            return 1
        for cid, name in chats.items():
            print(f"EMPLEO_TELEGRAM_CHAT_ID={cid}   ({name})")
        return 0

    if args.test_notify:
        if tg is None or not tg.chat_id:
            print("Faltan EMPLEO_TELEGRAM_TOKEN y/o EMPLEO_TELEGRAM_CHAT_ID (mira README_EMPLEO.md).")
            return 1
        ok = tg.send("✅ <b>Bot de empleo funcionando</b>\n\nSi lees esto, los avisos llegarán a este chat.\n\n" + HELP)
        print("Mensaje enviado." if ok else "Fallo al enviar: revisa el token y el chat id.")
        return 0 if ok else 1

    fetcher = Fetcher(cfg.user_agent, min_delay_per_host=cfg.request_pause)
    ctx = Context(cfg=cfg, fetcher=fetcher, http=http_session(), env=env)

    if args.check:
        ctx.report = []
        run_check(cfg, ctx)
        return 0

    if (tg is None or not tg.chat_id) and not args.dry_run:
        if os.getenv("GITHUB_ACTIONS") == "true":
            log.error("Faltan los secrets EMPLEO_TELEGRAM_TOKEN y/o EMPLEO_TELEGRAM_CHAT_ID (mira README_EMPLEO.md).")
            return 1
        log.warning("Sin EMPLEO_TELEGRAM_TOKEN / EMPLEO_TELEGRAM_CHAT_ID: las ofertas solo se mostrarán por pantalla.")

    state = State(args.state)
    if not args.dry_run and tg and tg.chat_id and not state.data.get("welcomed"):
        if tg.send("✅ <b>Bot de empleo en marcha</b>\n\n" + HELP):
            state.data["welcomed"] = True

    if not args.loop:
        asked = False if args.dry_run else process_commands(tg, state, cfg, status)
        if state.paused:
            log.info("En pausa (/reanudar en Telegram para volver a avisar).")
        else:
            res = run_cycle(cfg, state, ctx, tg, args.dry_run)
            if asked:
                report_search(tg, res)
        if not args.dry_run:
            state.save()
        return 0

    log.info("Bot en marcha: revisando cada %.0f min. Ctrl+C para salir.", cfg.interval_minutes)
    next_run, asked = 0.0, False
    try:
        while True:
            if time.time() >= next_run or asked:
                if state.paused:
                    log.info("En pausa (/reanudar en Telegram para volver a avisar).")
                else:
                    try:
                        res = run_cycle(cfg, state, ctx, tg, args.dry_run)
                        if asked:
                            report_search(tg, res)
                    except Exception:  # noqa: BLE001 - el bucle debe sobrevivir a errores puntuales
                        log.exception("Error en la revisión; reintento en la siguiente")
                if not args.dry_run:
                    state.save()
                next_run = time.time() + cfg.interval_minutes * 60 * random.uniform(0.9, 1.1)
                asked = False
            wait = int(min(50, max(1, next_run - time.time())))
            if tg is not None and not args.dry_run:
                asked = process_commands(tg, state, cfg, status, timeout=wait)
                state.save()
            else:
                time.sleep(wait)
    except KeyboardInterrupt:
        log.info("Saliendo.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
