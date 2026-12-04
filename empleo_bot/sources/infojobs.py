"""InfoJobs: API oficial (https://developer.infojobs.net). Necesita INFOJOBS_CLIENT_ID e INFOJOBS_CLIENT_SECRET.

La web de InfoJobs bloquea a los robots, así que solo se usa la API (con tus claves).
"""
from __future__ import annotations

import logging

import requests

from ..models import Job
from ..text import html_to_text, squash
from . import Context, parse_date

log = logging.getLogger(__name__)
NAME = "infojobs"
LIST_API = "https://api.infojobs.net/api/9/offer"
DETAIL_API = "https://api.infojobs.net/api/7/offer/{id}"


def _value(x) -> str | None:
    return x.get("value") if isinstance(x, dict) else (x or None)


def _workday(v: str | None) -> str | None:
    if not v or v.lower() in ("indiferente", "(seleccionar)"):
        return None
    return "Jornada completa" if v.lower().startswith("completa") else f"Jornada {v.lower()}"


def parse_offers(data: dict) -> list[Job]:
    jobs = []
    for o in data.get("offers") or []:
        if not o.get("id"):
            continue
        city, prov = o.get("city"), _value(o.get("province"))
        exp = _value(o.get("experienceMin"))
        tags = [t for t in (_value(o.get("contractType")), _workday(_value(o.get("workDay"))),
                            f"Experiencia: {exp}" if exp else None) if t]
        jobs.append(Job(
            source=NAME,
            source_id=str(o["id"]),
            title=squash(o.get("title")),
            url=o.get("link") or f"https://www.infojobs.net/of-i{o['id']}",
            company=(o.get("author") or {}).get("name"),
            location=", ".join(x for x in (city, prov) if x),
            description=html_to_text(o.get("requirementMin")),
            published=parse_date(o.get("published") or o.get("updated")),
            salary=o.get("salaryDescription") or None,
            tags=tags,
        ))
    return jobs


def parse_detail(data: dict) -> str:
    parts = [html_to_text(data.get(k)) for k in ("description", "minRequirements", "desiredRequirements")]
    return "\n".join(p for p in parts if p)


def _auth(ctx: Context):
    cid, secret = ctx.env.get("INFOJOBS_CLIENT_ID"), ctx.env.get("INFOJOBS_CLIENT_SECRET")
    return (cid, secret) if cid and secret else None


def search(ctx: Context) -> list[Job]:
    conf = ctx.cfg.source(NAME)
    if conf is None:
        return []
    auth = _auth(ctx)
    if not auth:
        ctx.note(NAME, LIST_API, "sin_claves", "faltan INFOJOBS_CLIENT_ID e INFOJOBS_CLIENT_SECRET (opcional)")
        return []
    out: dict[str, Job] = {}
    for prov in conf.get("provincias") or ["madrid"]:
        for q in ctx.cfg.queries:
            params = {"q": q, "province": prov, "maxResults": 50, "order": "updated-desc", "sinceDate": "_15_DAYS"}
            label = f"{LIST_API} «{q}» ({prov})"
            try:
                r = ctx.http.get(LIST_API, params=params, auth=auth, timeout=25)
            except requests.RequestException as e:
                ctx.note(NAME, label, "error", str(e)[:150])
                continue
            if r.status_code in (401, 403):
                ctx.note(NAME, LIST_API, "error", "claves de InfoJobs incorrectas")
                log.error("InfoJobs: claves incorrectas (HTTP %s)", r.status_code)
                return list(out.values())
            if r.status_code != 200:
                ctx.note(NAME, label, "error", f"HTTP {r.status_code}")
                continue
            try:
                jobs = parse_offers(r.json())
            except ValueError:
                ctx.note(NAME, label, "error", "respuesta no válida")
                continue
            ctx.note(NAME, label, "ok", f"{len(jobs)} ofertas")
            for j in jobs:
                out.setdefault(j.key, j)
    return list(out.values())


def load_detail(job: Job, ctx: Context) -> bool:
    auth = _auth(ctx)
    if not auth:
        return False
    try:
        r = ctx.http.get(DETAIL_API.format(id=job.source_id), auth=auth, timeout=25)
        if r.status_code != 200:
            return False
        desc = parse_detail(r.json())
    except (requests.RequestException, ValueError):
        return False
    if desc:
        job.description = desc
        job.has_detail = True
    return job.has_detail
