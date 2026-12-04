"""Fuente 1: feeds RSS públicos de Chollometro.

Cada chollo del feed trae el comercio (Amazon, MediaMarkt...) y el precio, así que
podemos filtrar por tienda y PVP sin tocar las webs de las tiendas.
"""
from __future__ import annotations

import email.utils
import logging
import re
import time
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup

from ..config import Config
from ..fetch import Fetcher
from ..models import DESCONOCIDO, TERCERO, TIENDA, Offer, classify_model, is_refurbished
from ..textutil import THIRD_PARTY_RE, parse_price, seller_candidates

log = logging.getLogger(__name__)

PEPPER_NS = "{http://www.pepper.com/rss}"


def seller_from_text(text: str, retailer) -> tuple[str, str | None]:
    """Decide si el texto indica venta directa de la tienda, de un tercero o nada claro."""
    cands = seller_candidates(text)
    if cands:
        first = cands[0]
        if retailer is not None and retailer.is_own_seller(first):
            return TIENDA, first
        if re.match(r"(?i)(la|el)\s+propi[oa]", first):
            return TIENDA, first
        return TERCERO, first
    if THIRD_PARTY_RE.search(text or ""):
        return TERCERO, "marketplace"
    return DESCONOCIDO, None


def parse_feed(xml_text: str, cfg: Config, now: float | None = None) -> list[Offer]:
    now = now or time.time()
    root = ET.fromstring(xml_text)
    channel = root.find("channel")
    items = channel.findall("item") if channel is not None else []
    min_console_price = min(cfg.pvp.values()) * cfg.precio_minimo_ratio
    offers = []
    for it in items:
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link).strip()
        desc_html = it.findtext("description") or ""
        desc = BeautifulSoup(desc_html, "lxml").get_text(" ", strip=True) if desc_html else ""

        pub = it.findtext("pubDate")
        if pub and cfg.chollometro_max_horas:
            try:
                ts = email.utils.parsedate_to_datetime(pub).timestamp()
                if now - ts > cfg.chollometro_max_horas * 3600:
                    continue
            except (TypeError, ValueError):
                pass

        merchant_el = it.find(PEPPER_NS + "merchant")
        merchant = merchant_el.get("name") if merchant_el is not None else None
        price = parse_price(merchant_el.get("price")) if merchant_el is not None else None
        if price is None:  # "<strong>649,99€ - MediaMarkt</strong>"
            m = re.search(r"<strong>\s*([\d.,]+)\s*€", desc_html)
            price = parse_price(m.group(1)) if m else None

        model = classify_model(title, price, min_console_price, extra_text=desc)
        if model is None:
            continue  # no es una consola PS5: ni lo registramos

        retailer = cfg.retailer_for_merchant(merchant)
        status, seller = seller_from_text(desc, retailer)
        offer = Offer(
            source="chollometro",
            key="cm:" + guid,
            title=title,
            url=link,
            price=price,
            retailer=retailer.key if retailer else None,
            retailer_name=retailer.nombre if retailer else merchant,
            available=True,
            seller=seller,
            seller_status=status,
            model=model,
            preorder=bool(re.search(r"(?i)\breserva", title)),
            condition="reacondicionado" if is_refurbished(title) else "nuevo",
        )
        offers.append(offer)
    return offers


def collect(cfg: Config, fetcher: Fetcher, report: list | None = None) -> list[Offer]:
    offers: dict[str, Offer] = {}
    for feed in cfg.chollometro_feeds:
        res = fetcher.get(feed)
        if report is not None:
            report.append(("chollometro", feed, res.state, res.detail))
        if not res.ok:
            log.warning("Chollometro %s: %s %s", feed, res.state, res.detail)
            continue
        try:
            for o in parse_feed(res.text, cfg):
                offers.setdefault(o.key, o)
        except ET.ParseError as e:
            log.warning("Chollometro %s: RSS no válido (%s)", feed, e)
    return list(offers.values())
