"""Randstad (ETT): ofertas a tiempo parcial por provincia (sin claves).

El listado da título, municipio, salario y fecha; la descripción se lee de la ficha (JSON-LD JobPosting).
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import Job
from ..text import html_to_text, squash
from . import Context, parse_date

log = logging.getLogger(__name__)
NAME = "randstad"


def _labelled(card, label: str) -> str | None:
    """Texto de la línea que empieza por la etiqueta oculta "Ubicación:" / "Salario:"."""
    for sr in card.select("span.rel_sr-only"):
        if sr.get_text(strip=True).lower().startswith(label):
            parent = sr.parent
            text = squash(parent.get_text(" ", strip=True))
            return squash(text[len(sr.get_text(strip=True)):]) or None
    return None


def parse_list(html: str, base_url: str) -> list[Job]:
    soup = BeautifulSoup(html, "lxml")
    jobs = []
    for card in soup.select("a[data-offerid]"):
        href = card.get("href")
        if not href or "/oferta/" not in href:
            continue
        title = squash(card.get("data-title") or (card.find("h3").get_text(" ", strip=True) if card.find("h3") else ""))
        text = card.get_text(" ", strip=True)
        m = re.search(r"publicada el (\d{1,2}/\d{1,2}/\d{4})", text)
        salary = _labelled(card, "salario")
        jobs.append(Job(
            source=NAME,
            source_id=card["data-offerid"],
            title=title,
            url=urljoin(base_url, href),
            company="Randstad",
            location=_labelled(card, "ubicaci") or card.get("data-province"),
            description="",
            published=parse_date(m.group(1)) if m else None,
            salary=None if not salary or salary.lower() == "no informado" else salary,
            tags=[t for t in [card.get("data-speciality")] if t],
        ))
    return jobs


def _job_posting(soup: BeautifulSoup) -> dict | None:
    for sc in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        raw = sc.string or sc.get_text() or ""
        try:
            data = json.loads(raw, strict=False)    # Randstad mete saltos de línea dentro de las cadenas
        except (json.JSONDecodeError, TypeError):
            continue
        nodes = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for n in nodes:
            if isinstance(n, dict) and "JobPosting" in str(n.get("@type")):
                return n
    return None


def parse_detail(html: str) -> dict:
    """-> {description, tags, company, published} de la ficha."""
    jp = _job_posting(BeautifulSoup(html, "lxml")) or {}
    exp = jp.get("experienceRequirements")
    candidates = [jp.get("description"), jp.get("responsibilities"), jp.get("jobBenefits"),
                  exp.get("description") if isinstance(exp, dict) else None]
    parts: list[str] = []
    for c in candidates:
        text = html_to_text(str(c)) if c else ""
        # la descripción de Randstad ya suele incluir el resto de campos: no repetirlos
        if text and squash(text)[:60] not in squash("\n".join(parts)):
            parts.append(text)
    tags = []
    if str(jp.get("employmentType", "")).upper() == "PART_TIME":
        tags.append("Jornada parcial")
    org = jp.get("hiringOrganization")
    return {
        "description": "\n".join(p for p in parts if p),
        "tags": tags,
        "company": org.get("name") if isinstance(org, dict) else None,
        "published": parse_date(jp.get("datePosted")),
    }


def search(ctx: Context) -> list[Job]:
    conf = ctx.cfg.source(NAME)
    if conf is None:
        return []
    pages = max(1, int(conf.get("paginas", 1)))
    out: dict[str, Job] = {}
    for base in conf.get("urls") or []:
        base = base.rstrip("/") + "/"
        for n in range(1, pages + 1):
            url = base if n == 1 else f"{base}pg-{n}/"
            res = ctx.fetcher.get(url)
            if not res.ok:
                ctx.note(NAME, url, res.state, res.detail)
                break
            jobs = parse_list(res.text, url)
            ctx.note(NAME, url, "ok", f"{len(jobs)} ofertas")
            for j in jobs:
                out.setdefault(j.key, j)
            if not jobs:
                break
    return list(out.values())


def load_detail(job: Job, ctx: Context) -> bool:
    res = ctx.fetcher.get(job.url)
    if not res.ok:
        log.info("Randstad: no se pudo leer %s (%s)", job.url, res.detail or res.state)
        return False
    d = parse_detail(res.text)
    if d["description"]:
        job.description = d["description"]
        job.has_detail = True
    job.tags = list(dict.fromkeys(job.tags + d["tags"]))
    job.company = d["company"] or job.company
    job.published = job.published or d["published"]
    return job.has_detail
