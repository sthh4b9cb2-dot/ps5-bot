"""Adzuna: API oficial gratuita (https://developer.adzuna.com). Necesita ADZUNA_APP_ID y ADZUNA_APP_KEY."""
from __future__ import annotations

import logging

import requests

from ..models import Job
from ..text import html_to_text, squash
from . import Context, parse_date

log = logging.getLogger(__name__)
NAME = "adzuna"
API = "https://api.adzuna.com/v1/api/jobs/es/search/1"

_CONTRACT_TIME = {"part_time": "Jornada parcial", "full_time": "Jornada completa"}
_CONTRACT_TYPE = {"permanent": "Indefinido", "contract": "Temporal"}


def _eur(v) -> str:
    return f"{float(v):,.0f} €".replace(",", ".")


def parse_results(data: dict) -> list[Job]:
    jobs = []
    for r in data.get("results") or []:
        if not r.get("id") or not r.get("redirect_url"):
            continue
        loc = r.get("location") or {}
        area = loc.get("area") or []
        location = loc.get("display_name") or ", ".join(reversed(area[1:]))
        salary = None
        if r.get("salary_min") and str(r.get("salary_is_predicted", "0")) != "1":
            lo, hi = r["salary_min"], r.get("salary_max") or r["salary_min"]
            salary = _eur(lo) if lo == hi else f"{_eur(lo)} - {_eur(hi)}"
        tags = [t for t in (_CONTRACT_TIME.get(r.get("contract_time")), _CONTRACT_TYPE.get(r.get("contract_type"))) if t]
        jobs.append(Job(
            source=NAME,
            source_id=str(r["id"]),
            title=squash(html_to_text(r.get("title"))),
            url=r["redirect_url"],
            company=(r.get("company") or {}).get("display_name"),
            location=location,
            description=html_to_text(r.get("description")),
            published=parse_date(r.get("created")),
            salary=salary,
            tags=tags,
        ))
    return jobs


def search(ctx: Context) -> list[Job]:
    if ctx.cfg.source(NAME) is None:
        return []
    app_id, app_key = ctx.env.get("ADZUNA_APP_ID"), ctx.env.get("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        ctx.note(NAME, API, "sin_claves", "faltan ADZUNA_APP_ID y ADZUNA_APP_KEY (opcional)")
        return []
    out: dict[str, Job] = {}
    for q in ctx.cfg.queries:
        params = {
            "app_id": app_id, "app_key": app_key, "results_per_page": 50, "sort_by": "date",
            "where": ctx.cfg.base, "distance": int(round(ctx.cfg.max_km)),
            "max_days_old": int(ctx.cfg.max_age_days) or 30, "content-type": "application/json",
            ("what_phrase" if " " in q.strip() else "what"): q,
        }
        try:
            r = ctx.http.get(API, params=params, timeout=25)
        except requests.RequestException as e:
            ctx.note(NAME, f"{API} «{q}»", "error", str(e)[:150])
            continue
        if r.status_code in (401, 403):
            ctx.note(NAME, API, "error", "claves de Adzuna incorrectas")
            log.error("Adzuna: claves incorrectas (HTTP %s)", r.status_code)
            break
        if r.status_code != 200:
            ctx.note(NAME, f"{API} «{q}»", "error", f"HTTP {r.status_code}")
            continue
        try:
            jobs = parse_results(r.json())
        except ValueError:
            ctx.note(NAME, f"{API} «{q}»", "error", "respuesta no válida")
            continue
        ctx.note(NAME, f"{API} «{q}»", "ok", f"{len(jobs)} ofertas")
        for j in jobs:
            out.setdefault(j.key, j)
    return list(out.values())
