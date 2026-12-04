"""Memoria entre ejecuciones (empleo_state.json): ofertas ya vistas, avisos enviados y ajustes del chat."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

PURGE_DAYS = 60
MAX_SENT = 40


class State:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.data: dict = {"seen": {}, "fingerprints": {}, "sent": [], "paused": False, "tg_offset": 0}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError) as e:
                log.warning("No se pudo leer %s (%s); empiezo de cero", self.path, e)

    # --- ofertas ---------------------------------------------------------------
    @property
    def seen(self) -> dict:
        return self.data.setdefault("seen", {})

    def is_seen(self, key: str) -> bool:
        return key in self.seen

    def mark_seen(self, key: str, ok: bool, why: str = "", now: float | None = None) -> None:
        self.seen[key] = {"ts": now or time.time(), "ok": ok, "why": why[:120]}

    def has_fingerprint(self, fp: str) -> bool:
        return fp in self.data.setdefault("fingerprints", {})

    def add_sent(self, key: str, fp: str, entry: dict, now: float | None = None) -> None:
        now = now or time.time()
        self.mark_seen(key, True, "avisada", now)
        self.data.setdefault("fingerprints", {})[fp] = now
        sent = self.data.setdefault("sent", [])
        sent.append({**entry, "ts": now})
        del sent[:-MAX_SENT]

    @property
    def sent(self) -> list[dict]:
        return self.data.setdefault("sent", [])

    # --- chat ------------------------------------------------------------------
    @property
    def paused(self) -> bool:
        return bool(self.data.get("paused"))

    @paused.setter
    def paused(self, value: bool) -> None:
        self.data["paused"] = bool(value)

    @property
    def tg_offset(self) -> int:
        return int(self.data.get("tg_offset") or 0)

    @tg_offset.setter
    def tg_offset(self, value: int) -> None:
        self.data["tg_offset"] = int(value)

    def save(self) -> None:
        cutoff = time.time() - PURGE_DAYS * 86400
        self.data["seen"] = {k: v for k, v in self.seen.items() if v.get("ts", 0) >= cutoff}
        self.data["fingerprints"] = {k: v for k, v in self.data.get("fingerprints", {}).items() if v >= cutoff}
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
