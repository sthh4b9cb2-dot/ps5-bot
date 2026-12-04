"""Memoria entre ejecuciones (state.json) para no repetir avisos."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

PURGE_DAYS = 30


class State:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.data: dict = {"notified": {}, "last_web_check": 0}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError) as e:
                log.warning("No se pudo leer %s (%s); empiezo de cero", self.path, e)

    @property
    def notified(self) -> dict:
        return self.data.setdefault("notified", {})

    def should_notify(self, key: str, price: float | None, renotify_hours: float, now: float | None = None) -> bool:
        now = now or time.time()
        e = self.notified.get(key)
        if not e or not e.get("matching", True):
            return True                                   # nueva o vuelve a estar disponible
        if price is not None and e.get("price") is not None and price < e["price"] - 0.5:
            return True                                   # ha bajado de precio
        if key.startswith("web:") and renotify_hours and now - e.get("ts", 0) >= renotify_hours * 3600:
            return True                                   # sigue disponible: recordatorio
        return False

    def mark_notified(self, key: str, price: float | None, title: str, now: float | None = None) -> None:
        self.notified[key] = {"price": price, "ts": now or time.time(), "title": title[:120], "matching": True}

    def mark_not_matching(self, key: str) -> None:
        if key in self.notified:
            self.notified[key]["matching"] = False

    def web_due(self, interval_minutes: float, now: float | None = None) -> bool:
        now = now or time.time()
        return now - float(self.data.get("last_web_check", 0)) >= interval_minutes * 60 - 30

    def set_web_checked(self, now: float | None = None) -> None:
        self.data["last_web_check"] = now or time.time()

    def save(self) -> None:
        cutoff = time.time() - PURGE_DAYS * 86400
        self.data["notified"] = {k: v for k, v in self.notified.items() if v.get("ts", 0) >= cutoff}
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
