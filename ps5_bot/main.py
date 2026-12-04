"""Bucle principal y línea de comandos."""
from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time
from pathlib import Path

from .config import MODELO_NOMBRE, load_config
from .fetch import Fetcher
from .filters import evaluate
from .notify import format_offer, notifiers_from_env, send_all
from .sources import chollometro, webpages
from .state import State
from .textutil import format_eur

log = logging.getLogger("ps5_bot")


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


def run_cycle(cfg, state: State, fetcher: Fetcher, notifiers, dry_run: bool = False,
              force_web: bool = False) -> int:
    offers = []
    if cfg.chollometro_activo:
        offers += chollometro.collect(cfg, fetcher)
    if cfg.web_activo and cfg.productos and (force_web or state.web_due(cfg.web_intervalo_minutos)):
        offers += webpages.collect(cfg, fetcher)
        state.set_web_checked()

    sent = 0
    for o in offers:
        d = evaluate(o, cfg)
        if not d.ok:
            log.debug("Descartado: %s | %s | %s", o.retailer_name, o.title[:60], "; ".join(d.reasons))
            state.mark_not_matching(o.key)
            continue
        if not state.should_notify(o.key, o.price, cfg.renotificar_horas):
            log.info("Ya avisado: %s %s en %s", o.title[:60], format_eur(o.price), o.retailer_name)
            continue
        title, body = format_offer(o, cfg)
        log.info("¡OFERTA! %s -> %s", title, o.url)
        if dry_run:
            print(f"\n[dry-run] {title}\n{body}\n{o.url}\n", flush=True)
            ok = True
        else:
            ok = send_all(notifiers, title, body, o.url)
        if ok:
            state.mark_notified(o.key, o.price, o.title)
            sent += 1
    state.save()
    log.info("Ciclo terminado: %d consolas revisadas, %d avisos", len(offers), sent)
    return sent


def run_check(cfg, fetcher: Fetcher) -> None:
    """Diagnóstico: qué fuentes responden y qué se ha leído de cada una. No avisa ni guarda nada."""
    report: list = []
    offers = []
    if cfg.chollometro_activo:
        offers += chollometro.collect(cfg, fetcher, report)
    if cfg.web_activo:
        offers += webpages.collect(cfg, fetcher, report)

    print("\n== Fuentes ==")
    for kind, url, st, detail in report:
        icon = {"ok": "✅", "bloqueado": "⛔", "robots": "🚫", "no_encontrado": "❓"}.get(st, "⚠️")
        print(f"{icon} [{kind}] {st:<13} {url}" + (f"  — {detail}" if detail else ""))

    print("\n== Lecturas ==")
    if not offers:
        print("(ninguna consola vigilada encontrada ahora mismo en las fuentes que responden)")
    for o in offers:
        d = evaluate(o, cfg)
        print(f"{'🔔 AVISARÍA' if d.ok else '·  descarta'} | {o.retailer_name or '?':<14} | "
              f"{MODELO_NOMBRE.get(o.model or '', '¿?'):<16} | {format_eur(o.price):>11} | "
              f"stock={o.available} | vendedor={o.seller_status}({o.seller or '-'})")
        print(f"    {o.title[:100]}\n    {o.url}")
        if not d.ok:
            print("    motivo: " + "; ".join(d.reasons))
    blocked = [r for r in report if r[0] == "web" and r[2] != "ok"]
    if blocked:
        print(f"\nNota: {len(blocked)} ficha(s) no se han podido leer. Las webs con protección anti-bot "
              "suelen bloquear servidores (p. ej. GitHub Actions); desde una conexión doméstica funcionan "
              "más a menudo. El bot no intenta saltarse esos bloqueos: Chollometro sigue cubriendo esas tiendas.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ps5_bot", description="Avisos de PS5 y Xbox Series X a PVP vendidas por la propia tienda.")
    ap.add_argument("--config", default=os.getenv("PS5_BOT_CONFIG", "config.yaml"))
    ap.add_argument("--state", default=os.getenv("PS5_BOT_STATE", "state.json"))
    ap.add_argument("--loop", action="store_true", help="ejecutar sin parar (intervalo de config.yaml)")
    ap.add_argument("--dry-run", action="store_true", help="no envía avisos, solo los muestra")
    ap.add_argument("--check", action="store_true", help="diagnóstico de fuentes, sin avisar")
    ap.add_argument("--test-notify", action="store_true", help="envía una notificación de prueba")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    load_dotenv(Path(".env"))

    cfg = load_config(args.config)
    notifiers = notifiers_from_env()
    fetcher = Fetcher(cfg.user_agent, min_delay_per_host=cfg.web_pausa_segundos)

    if args.test_notify:
        if not notifiers:
            missing = [k for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID") if not os.getenv(k)]
            print("No hay notificaciones configuradas: define TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID y/o NTFY_TOPIC.")
            if len(missing) == 1:
                print(f"Tienes Telegram a medias: falta {missing[0]}.")
            return 1
        ok = send_all(notifiers, "✅ Bot de consolas funcionando",
                      "Si lees esto, las notificaciones están bien configuradas.", None)
        print("Notificación enviada." if ok else "Fallo al enviar: revisa el log.")
        return 0 if ok else 1

    if args.check:
        run_check(cfg, fetcher)
        return 0

    if not notifiers and not args.dry_run:
        log.warning("Sin TELEGRAM_* ni NTFY_TOPIC: las ofertas solo se mostrarán por consola.")

    state = State(args.state)
    if not args.loop:
        run_cycle(cfg, state, fetcher, notifiers, args.dry_run)
        return 0

    log.info("Bot en marcha: revisando cada %.0f min (fichas de tiendas cada %.0f min). Ctrl+C para salir.",
             cfg.intervalo_minutos, cfg.web_intervalo_minutos)
    try:
        while True:
            try:
                run_cycle(cfg, state, fetcher, notifiers, args.dry_run)
            except Exception:  # noqa: BLE001 - el bucle debe sobrevivir a errores puntuales
                log.exception("Error en el ciclo; reintento en el siguiente")
            time.sleep(cfg.intervalo_minutos * 60 * random.uniform(0.85, 1.15))
    except KeyboardInterrupt:
        log.info("Saliendo.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
