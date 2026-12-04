"""Trabajos.com: páginas de «fin de semana» por provincia (sin claves)."""
from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import Job
from ..text import squash
from . import Context, parse_date

log = logging.getLogger(__name__)
NAME = "trabajos"
BASE = "https://www.trabajos.com"


def parse_list(html: str, base_url: str = BASE) -> list[Job]:
    soup = BeautifulSoup(html, "lxml")
    jobs = []
    for card in soup.select("div.card.oferta"):
        a = card.select_one("a.oferta")
        if not a or not a.get("href"):
            continue
        url = urljoin(base_url, a["href"])
        m = re.search(r"/ofertas/(\d+)", url)
        jid = a.get("data-j4m_val") or (m.group(1) if m else url)
        company = card.select_one("a.empresa")
        loc = card.select_one("span.location")
        fecha = card.select_one("span.fecha")
        desc = card.select_one("div.doextended, div.do")
        tags = [squash(s.get_text(" ", strip=True)) for s in card.select("p.oi span")]
        salary = next((t for t in tags if "€" in t), None)
        jobs.append(Job(
            source=NAME,
            source_id=str(jid),
            title=squash(a.get_text(" ", strip=True)),
            url=url,
            company=squash(company.get_text(" ", strip=True)) if company else None,
            location=re.sub(r"\s+,", ",", squash(loc.get_text(" ", strip=True))) if loc else None,
            description=desc.get_text("\n", strip=True) if desc else "",
            published=parse_date(fecha.get_text(strip=True)) if fecha else None,
            salary=salary,
            tags=[t for t in tags if t and t != salary],
        ))
    return jobs


def parse_detail(html: str) -> tuple[str, list[str], str | None]:
    """-> (descripción completa, etiquetas [contrato, jornada, experiencia], salario)."""
    soup = BeautifulSoup(html, "lxml")
    root = soup.select_one("#veroferta") or soup
    parts = []
    for div in root.select("div.subtitulo"):
        text = div.get_text("\n", strip=True)
        if text and not text.lower().startswith("nunca env"):
            parts.append(text)
    tags, salary = [], None
    for d in root.select("div.requisitos div.detalle"):
        text = squash(d.get_text(" ", strip=True))
        label, _, value = text.partition(":")
        value = value.strip()
        if not value:
            continue
        if label.lower().startswith("salario"):
            salary = None if value.lower() == "a convenir" else value
        else:
            tags.append(value if not label.lower().startswith("años") else f"Experiencia: {value}")
    return "\n".join(parts), tags, salary


def search(ctx: Context) -> list[Job]:
    conf = ctx.cfg.source(NAME)
    if conf is None:
        return []
    out: dict[str, Job] = {}
    for url in conf.get("urls") or []:
        res = ctx.fetcher.get(url)
        if not res.ok:
            ctx.note(NAME, url, res.state, res.detail)
            continue
        jobs = parse_list(res.text, url)
        ctx.note(NAME, url, "ok", f"{len(jobs)} ofertas")
        for j in jobs:
            out.setdefault(j.key, j)
    return list(out.values())


def load_detail(job: Job, ctx: Context) -> bool:
    res = ctx.fetcher.get(job.url)
    if not res.ok:
        log.info("Trabajos.com: no se pudo leer %s (%s)", job.url, res.detail or res.state)
        return False
    desc, tags, salary = parse_detail(res.text)
    if desc:
        job.description = desc
    if tags:
        job.tags = list(dict.fromkeys(tags))
    job.salary = salary or job.salary
    job.has_detail = bool(desc)
    return job.has_detail
