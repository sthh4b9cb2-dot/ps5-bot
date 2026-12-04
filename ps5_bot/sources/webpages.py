"""Fuente 2: fichas de producto de las tiendas (URLs en config.yaml).

- Amazon: se mira quién tiene la "caja de compra" (merchantID de Amazon.es) y el stock.
- Resto: datos estructurados schema.org (JSON-LD: precio, stock y vendedor), que
  MediaMarkt, Fnac, Carrefour, GAME, PcComponentes o El Corte Inglés publican
  en sus fichas, con reglas de respaldo sobre el HTML.
"""
from __future__ import annotations

import json
import logging
import re

from bs4 import BeautifulSoup

from ..config import Config, Producto, Retailer
from ..fetch import Fetcher, FetchResult
from ..models import DESCONOCIDO, TERCERO, TIENDA, Offer, classify_model, is_refurbished
from ..textutil import THIRD_PARTY_RE, norm_text, parse_price, seller_candidates

log = logging.getLogger(__name__)

AMAZON_ES_MERCHANT = "A1AT7YVPFBWXBL"

_AVAIL_YES = ("instock", "limitedavailability", "onlineonly", "instoreonly")
_AVAIL_PRE = ("preorder", "presale", "backorder")
_AVAIL_NO = ("outofstock", "soldout", "discontinued")


# --- JSON-LD -------------------------------------------------------------------

def _iter_jsonld(soup: BeautifulSoup):
    for sc in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        raw = sc.string or sc.get_text() or ""
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                yield node
                for k in ("@graph", "mainEntity", "itemListElement", "hasVariant"):
                    if k in node:
                        stack.append(node[k])


def _types(node: dict) -> list[str]:
    t = node.get("@type", [])
    return [x.lower() for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]


def _availability(value) -> tuple[bool | None, bool]:
    """-> (disponible, es_reserva)"""
    v = norm_text(str(value or "")).rsplit("/", 1)[-1].replace(" ", "")
    if not v:
        return None, False
    if any(v.startswith(x) for x in _AVAIL_PRE):
        return True, True
    if any(v.startswith(x) for x in _AVAIL_YES):
        return True, False
    if any(v.startswith(x) for x in _AVAIL_NO):
        return False, False
    return None, False


def _seller_name(offer: dict) -> str | None:
    s = offer.get("seller") or offer.get("offeredBy")
    if isinstance(s, list):
        s = s[0] if s else None
    if isinstance(s, dict):
        return s.get("name") or s.get("legalName")
    if isinstance(s, str):
        return s
    return None


def parse_jsonld_product(soup: BeautifulSoup) -> dict | None:
    """Devuelve {title, price, available, preorder, seller} de la primera oferta útil."""
    for node in _iter_jsonld(soup):
        if "product" not in _types(node) and "productgroup" not in _types(node):
            continue
        offers = node.get("offers")
        offers = offers if isinstance(offers, list) else [offers] if offers else []
        flat = []
        for o in offers:
            if not isinstance(o, dict):
                continue
            if "aggregateoffer" in _types(o) and o.get("offers"):
                sub = o["offers"]
                flat.extend(sub if isinstance(sub, list) else [sub])
            flat.append(o)
        best = None
        for o in flat:
            if not isinstance(o, dict):
                continue
            price = parse_price(o.get("price") or o.get("lowPrice")
                                or (o.get("priceSpecification") or {}).get("price"))
            avail, pre = _availability(o.get("availability"))
            cand = {"title": node.get("name"), "price": price, "available": avail,
                    "preorder": pre, "seller": _seller_name(o),
                    "condition": norm_text(str(o.get("itemCondition") or "")).rsplit("/", 1)[-1]}
            # preferimos ofertas con precio y en stock
            score = (price is not None) + (avail is True) * 2
            if best is None or score > best[0]:
                best = (score, cand)
        if best:
            return best[1]
        return {"title": node.get("name"), "price": None, "available": None, "preorder": False, "seller": None}
    return None


# --- Respaldo HTML ------------------------------------------------------------

_NO_STOCK = re.compile(r"\b(agotado|sin stock|no disponible|fuera de stock|temporalmente sin existencias|avisame cuando)\b")
_YES_STOCK = re.compile(r"\b(anadir al carrito|anadir a la cesta|anadir a cesta|comprar ahora|en stock)\b")


def _meta(soup, *names) -> str | None:
    for n in names:
        el = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n}) \
            or soup.find("meta", attrs={"itemprop": n})
        if el and el.get("content"):
            return el["content"]
    return None


def _html_fallback(soup: BeautifulSoup) -> dict:
    title = _meta(soup, "og:title") or (soup.title.get_text(strip=True) if soup.title else "")
    price = parse_price(_meta(soup, "product:price:amount", "og:price:amount", "price"))
    text = norm_text(soup.get_text(" ", strip=True))
    avail = None
    if _NO_STOCK.search(text):
        avail = False
    elif _YES_STOCK.search(text):
        avail = True
    return {"title": title, "price": price, "available": avail, "preorder": False, "seller": None}


def _seller_from_html(soup: BeautifulSoup, retailer: Retailer | None) -> tuple[str, str | None]:
    text = soup.get_text(" ", strip=True)
    cands = seller_candidates(text)
    if cands:
        first = cands[0]
        if retailer is not None and retailer.is_own_seller(first):
            return TIENDA, first
        return TERCERO, first
    if THIRD_PARTY_RE.search(text):
        return TERCERO, "marketplace"
    return DESCONOCIDO, None


# --- Amazon -----------------------------------------------------------------------

def parse_amazon(soup: BeautifulSoup, html: str, retailer: Retailer | None) -> dict:
    title_el = soup.select_one("#productTitle")
    title = title_el.get_text(" ", strip=True) if title_el else (soup.title.get_text(strip=True) if soup.title else "")

    price = None
    for sel in ("#corePrice_feature_div span.a-offscreen", "#corePriceDisplay_desktop_feature_div span.a-offscreen",
                "#apex_offerDisplay_desktop span.a-offscreen", "#price_inside_buybox", "#priceblock_ourprice",
                "span.a-price span.a-offscreen"):
        el = soup.select_one(sel)
        if el and parse_price(el.get_text()):
            price = parse_price(el.get_text())
            break

    own_id = (retailer.amazon_merchant_id if retailer and retailer.amazon_merchant_id else AMAZON_ES_MERCHANT)
    merchant_id = None
    el = soup.select_one("input#merchantID, input[name=merchantID]")
    if el and el.get("value"):
        merchant_id = el["value"].strip()
    else:
        m = re.search(r'"merchantI[dD]"\s*:\s*"([A-Z0-9]{8,20})"', html)
        merchant_id = m.group(1) if m else None

    seller = None
    for sel in ("#merchantInfoFeature_feature_div .offer-display-feature-text-message",
                "#sellerProfileTriggerId", "#merchant-info", "#tabular-buybox .tabular-buybox-text"):
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            seller = el.get_text(" ", strip=True)
            break

    if merchant_id:
        status = TIENDA if merchant_id == own_id else TERCERO
        seller = seller or ("Amazon" if status == TIENDA else merchant_id)
    elif seller:
        cands = seller_candidates("vendido por " + seller) or [seller]
        status = TIENDA if (retailer and retailer.is_own_seller(cands[0])) else TERCERO
    else:
        status = DESCONOCIDO

    avail_el = soup.select_one("#availability")
    avail_txt = norm_text(avail_el.get_text(" ", strip=True)) if avail_el else ""
    has_cart = soup.select_one("#add-to-cart-button, #buy-now-button") is not None
    if re.search(r"no disponible|otros vendedores|estos vendedores|no esta disponible", avail_txt):
        available = False
    elif "en stock" in avail_txt or re.search(r"quedan? \d+", avail_txt):
        available = True
    elif has_cart and price is not None:
        available = True
    else:
        available = False   # sin botón de compra no hay oferta de Amazon que valga
    preorder = bool(re.search(r"reserva", avail_txt)) or soup.select_one("#preorder-button, #buy-now-button-preorder") is not None
    if preorder:
        available = True
    return {"title": title, "price": price, "available": available, "preorder": preorder,
            "seller": seller, "seller_status": status}


def _condition(data: dict) -> str:
    cond = (data.get("condition") or "").replace(" ", "")
    if "used" in cond or "damaged" in cond:
        return "usado"
    if "refurbished" in cond or is_refurbished(data.get("title")):
        return "reacondicionado"
    return "nuevo"


# --- Entrada -------------------------------------------------------------------------

def parse_product_page(html: str, url: str, cfg: Config, retailer: Retailer | None,
                       producto: Producto | None = None) -> Offer:
    soup = BeautifulSoup(html, "lxml")
    is_amazon = retailer is not None and (retailer.amazon_merchant_id or retailer.key == "amazon")
    if is_amazon:
        data = parse_amazon(soup, html, retailer)
        status, seller = data["seller_status"], data["seller"]
    else:
        data = parse_jsonld_product(soup) or {}
        fb = _html_fallback(soup)
        for k in ("title", "price", "available"):  # solo rellenamos huecos, no corregimos el JSON-LD
            if data.get(k) in (None, "") and fb.get(k) not in (None, ""):
                data[k] = fb[k]
        if data.get("seller"):
            seller = data["seller"]
            status = TIENDA if retailer and retailer.is_own_seller(seller) else TERCERO
        else:
            status, seller = _seller_from_html(soup, retailer)

    title = (producto.nombre if producto and producto.nombre else None) or data.get("title") or url
    min_console_price = min(cfg.pvp.values()) * cfg.precio_minimo_ratio
    model = (producto.modelo if producto and producto.modelo else None) \
        or classify_model(data.get("title") or "", data.get("price"), min_console_price)

    return Offer(
        source="web",
        key="web:" + url,
        title=title,
        url=url,
        price=data.get("price"),
        retailer=retailer.key if retailer else None,
        retailer_name=retailer.nombre if retailer else None,
        available=data.get("available"),
        seller=seller,
        seller_status=status,
        model=model,
        preorder=bool(data.get("preorder")),
        condition=_condition(data),
    )


def collect(cfg: Config, fetcher: Fetcher, report: list | None = None) -> list[Offer]:
    offers = []
    for p in cfg.productos:
        retailer = cfg.tiendas.get(p.tienda) if p.tienda else cfg.retailer_for_url(p.url)
        res: FetchResult = fetcher.get(p.url)
        if report is not None:
            report.append(("web", p.url, res.state, res.detail))
        if not res.ok:
            log.warning("%s: %s (%s)", retailer.nombre if retailer else p.url, res.detail or res.state, p.url)
            continue
        try:
            offers.append(parse_product_page(res.text, p.url, cfg, retailer, p))
        except Exception as e:  # una ficha rara no debe tumbar el ciclo
            log.exception("Error analizando %s: %s", p.url, e)
    return offers
