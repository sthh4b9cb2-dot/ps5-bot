"""Jooble: API oficial gratuita (https://jooble.org/api/about). Necesita JOOBLE_API_KEY."""
from __future__ import annotations

import hashlib
import logging

import requests

from ..models import Job
from ..text import html_to_text, squash
from . import Context, parse_date

log = logging.getLogger(__name__)
NAME = "jooble"
API = "https://jooble.org/api/"
_RADII = (0, 4, 8, 16, 26, 40, 80)       # km que acepta la API


def parse_jobs(data: dict) -> list[Job]:
    jobs = []
    for j in data.get("jobs") or []:
        link = j.get("link")
        if not link:
            continue
        jid = str(j.get("id") or hashlib.sha1(link.encode()).hexdigest()[:16])
        jobs.append(Job(
            source=NAME,
            source_id=jid,
            title=squash(html_to_text(j.get("title"))),
            url=link,
            company=j.get("company") or None,
            location=j.get("location") or None,
            description=html_to_text(j.get("snippet")),
            published=parse_date(j.get("updated")),
            salary=j.get("salary") or None,
            tags=[t for t in [j.get("type")] if t],
        ))
    return jobs


def search(ctx: Context) -> list[Job]:
    if ctx.cfg.source(NAME) is None:
        return []
    key = ctx.env.get("JOOBLE_API_KEY")
    if not key:
        ctx.note(NAME, API, "sin_claves", "falta JOOBLE_API_KEY (opcional)")
        return []
    radius = next((r for r in _RADII if r >= ctx.cfg.max_km), _RADII[-1])
    out: dict[str, Job] = {}
    for q in ctx.cfg.queries:
        body = {"keywords": q, "location": ctx.cfg.base, "radius": str(radius), "page": "1"}
        try:
            r = ctx.http.post(API + key, json=body, timeout=25)
        except requests.RequestException as e:
            ctx.note(NAME, f"{API} «{q}»", "error", str(e)[:150])
            continue
        if r.status_code in (401, 403):
            ctx.note(NAME, API, "error", f"Jooble ha rechazado la clave (HTTP {r.status_code})")
            break
        if r.status_code != 200:
            ctx.note(NAME, f"{API} «{q}»", "error", f"HTTP {r.status_code}")
            continue
        try:
            jobs = parse_jobs(r.json())
        except ValueError:
            ctx.note(NAME, f"{API} «{q}»", "error", "respuesta no válida")
            continue
        ctx.note(NAME, f"{API} «{q}»", "ok", f"{len(jobs)} ofertas")
        for j in jobs:
            out.setdefault(j.key, j)
    return list(out.values())
