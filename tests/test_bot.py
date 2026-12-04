import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from ps5_bot.config import load_config
from ps5_bot.fetch import looks_blocked
from ps5_bot.filters import evaluate
from ps5_bot.models import DESCONOCIDO, TERCERO, TIENDA, Offer, classify_model
from ps5_bot.notify import NtfyNotifier, TelegramNotifier, format_offer
from ps5_bot.sources.chollometro import parse_feed
from ps5_bot.sources.webpages import parse_product_page
from ps5_bot.state import State
from ps5_bot.textutil import parse_price, seller_candidates

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config.yaml")


# --- texto --------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("649,99€", 649.99), ("899€", 899.0), ("1.299,00 €", 1299.0), ("1.588€", 1588.0),
    ("899.99", 899.99), (599, 599.0), ("1 299,00 €", 1299.0), ("1,299.50", 1299.5), ("gratis", None),
])
def test_parse_price(raw, expected):
    assert parse_price(raw) == expected


def test_seller_candidates():
    assert seller_candidates("Vendido y enviado por El Corte Inglés y con envío gratis")[0] == "El Corte Inglés"
    assert seller_candidates("Vendido por Amazon.es. Enviado por Amazon")[0] == "Amazon"
    assert seller_candidates("Vendedor: GamerShop")[0] == "GamerShop"


@pytest.mark.parametrize("title,price,expected", [
    ("Playstation 5 Consola Estandar Modelo Slim", None, "estandar"),
    ("Playstation 5 Consola Digital Modelo Slim", None, "digital"),
    ("Consola - Sony PS5 Pro 2025, 2 TB SSD, 1 mando, Digital, sin lector de discos, Blanco", None, "pro"),
    ("Consola PlayStation®5 Pro - 2 TB", None, "pro"),
    ("PlayStation 5 Modelo Pro", None, "pro"),
    ("Consola - Sony PS5 Slim Digital Edition, 825 GB SSD, 4K, 2 mandos DualSense, Chasis E", None, "digital"),
    ("PS5 con lector + EA Sports FC 26", 649.99, "estandar"),
    ("PS5 a 549€", 549.0, "estandar"),
    ("Mando inalámbrico DualSense para PS5 - Blanco", 59.99, None),
    ("Soporte vertical para consola PS5 Slim", 19.99, None),
    ("Lector de discos para PS5 Digital", 119.99, None),
    ("EA Sports FC 26 PS5", 69.99, None),
    ("Ghost of Yotei - PS5 Pro Enhanced", 79.99, None),
    ("PS5 Slim Digital (Reacondicionado)", 499.0, "digital"),     # se marca aparte como reacondicionada
    ("PS5 Slim Digital segunda mano", 399.0, None),
    ("PlayStation 5 Consola de edición digital (SLIM) - Versión KSA", 520.0, None),
    ("PlayStation Portal para PS5", 249.99, None),
    ("PS VR2 PS5", 449.99, None),
    ("Xbox Series X vs PS5: comparativa", 549.0, None),
    ("PS5 Slim sin lector", 549.0, "digital"),
    # Xbox Series X
    ("Consola Xbox Series X 1TB", None, "xbox_x"),
    ("Xbox Series X", 799.99, "xbox_x"),
    ("Microsoft Xbox Series X Digital Edition 1TB Blanca", None, "xbox_x_digital"),
    ("Xbox Series X 2TB Galaxy Black Special Edition", None, "xbox_x"),
    ("Mando inalámbrico Xbox Series X|S - Carbon Black", 59.99, None),
    ("Tarjeta de expansión Seagate 1TB para Xbox Series X", 199.0, None),
    ("Consola Xbox Series S 512GB", 399.0, "xbox_s"),
    ("Microsoft Xbox Series S 1TB Carbon Black", None, "xbox_s_1tb"),
    ("Xbox Series S", 499.99, "xbox_s"),
    ("Funda para Xbox Series S", 19.99, None),
    ("Tarjeta de expansión Seagate 512GB Xbox Series S", 99.0, None),
    ("Xbox Series S reacondicionada", 279.0, "xbox_s"),
    ("Forza Horizon 6 - Xbox Series X", 69.99, None),
    ("Xbox Series X reacondicionada", 599.0, "xbox_x"),
])
def test_classify_model(title, price, expected):
    assert classify_model(title, price, min_console_price=299.0) == expected


# --- Chollometro ------------------------------------------------------------

def test_chollometro_feed(cfg):
    now = datetime.fromisoformat("2026-12-04T11:00:00+01:00").timestamp()
    offers = {o.key.rsplit("-", 1)[-1]: o for o in parse_feed((FIX / "chollometro_ps5.xml").read_text(), cfg, now=now)}
    # el mando (5) y el chollo antiguo (9) ni se registran
    assert set(offers) == {"1", "2", "3", "4", "6", "7", "8"}

    decisions = {k: evaluate(o, cfg) for k, o in offers.items()}
    assert decisions["1"].ok and offers["1"].seller_status == TIENDA and offers["1"].model == "digital"
    assert decisions["2"].ok and offers["2"].model == "pro" and offers["2"].retailer == "amazon"
    assert not decisions["3"].ok and offers["3"].seller_status == TERCERO          # tercero y caro
    assert any("PVP" in r for r in decisions["3"].reasons)
    assert not decisions["4"].ok and offers["4"].seller_status == TERCERO          # marketplace Carrefour
    assert not decisions["6"].ok and "tienda no incluida" in decisions["6"].reasons[0]  # Wallapop
    assert decisions["7"].ok and offers["7"].seller_status == DESCONOCIDO          # avisa con ⚠️
    assert offers["8"].condition == "reacondicionado" and decisions["8"].ok        # reacondicionada a 499 €


def test_xbox_offer(cfg):
    o = Offer("chollometro", "k", "Consola Xbox Series X 1TB", "u", 799.99, "game", "GAME", True, "GAME", TIENDA,
              classify_model("Consola Xbox Series X 1TB"))
    assert o.model == "xbox_x" and evaluate(o, cfg).ok
    o.price = 849.0
    assert not evaluate(o, cfg).ok
    title, _ = format_offer(Offer("web", "k", "t", "u", 749.99, "microsoft", "Microsoft Store", True,
                                  "Microsoft", TIENDA, "xbox_x_digital"), cfg)
    assert title == "🎮 Xbox Series X Digital a 749,99 € en Microsoft Store"


def test_reacondicionadas(cfg):
    from ps5_bot.models import is_refurbished
    assert is_refurbished("REACONDICIONADO Seminuevo Muy bueno Consola Sony PS5")
    assert is_refurbished("Xbox Series S (Renewed)") and not is_refurbished("Consola PS5 Pro")

    def reac(price, seller_status=TIENDA):
        return Offer("chollometro", "k", "PS5 Digital reacondicionada", "u", price, "mediamarkt", "MediaMarkt",
                     True, "MediaMarkt", seller_status, "digital", condition="reacondicionado")
    assert evaluate(reac(349.0), cfg).ok
    assert not evaluate(reac(649.0), cfg).ok                    # más cara que la nueva
    assert not evaluate(reac(120.0), cfg).ok                    # sospechosamente barata
    assert not evaluate(reac(349.0, TERCERO), cfg).ok           # vendedor externo
    title, body = format_offer(reac(349.0), cfg)
    assert title == "♻️ PS5 Digital REACONDICIONADA a 349,00 € en MediaMarkt" and "no es nueva" in body

    cfg2 = load_config(ROOT / "config.yaml")
    cfg2.reac_activo = False
    assert not evaluate(reac(349.0), cfg2).ok
    cfg2.reac_activo, cfg2.reac_max_ratio = True, 0.5          # solo si cuesta <= 50 % del PVP
    assert not evaluate(reac(349.0), cfg2).ok and evaluate(reac(280.0), cfg2).ok

    url = "https://www.mediamarkt.es/es/product/_reacondicionado-consola-1617655.html"
    page = _jsonld_page("REACONDICIONADO Consola Sony PS5 Slim Digital", 399, "InStock", "MediaMarkt")
    o = parse_product_page(page, url, cfg, cfg.retailer_for_url(url))
    assert o.condition == "reacondicionado" and o.model == "digital" and evaluate(o, cfg).ok


def test_vendedor_no_confirmado_ignorar(cfg):
    o = Offer("chollometro", "k", "PS5 Pro", "u", 899.99, "amazon", "Amazon", True, None, DESCONOCIDO, "pro")
    assert evaluate(o, cfg).ok
    cfg2 = load_config(ROOT / "config.yaml")
    cfg2.vendedor_no_confirmado = "ignorar"
    assert not evaluate(o, cfg2).ok


# --- fichas de tienda ---------------------------------------------------------

def test_game_page_real_jsonld(cfg):
    html = (FIX / "game_pro_agotado.html").read_text(encoding="utf-8")
    url = "https://www.game.es/playstation-5-modelo-pro/236300"
    o = parse_product_page(html, url, cfg, cfg.retailer_for_url(url))
    assert o.retailer == "game" and o.model == "pro"
    assert o.price == 799.99 and o.available is False
    assert o.seller_status == TIENDA
    assert evaluate(o, cfg).reasons == ["sin stock"]


def _jsonld_page(name, price, availability, seller):
    data = {"@context": "https://schema.org", "@type": "Product", "name": name,
            "offers": {"@type": "Offer", "price": price, "priceCurrency": "EUR",
                       "availability": f"https://schema.org/{availability}",
                       "seller": {"@type": "Organization", "name": seller}}}
    return f'<html><head><title>{name}</title><script type="application/ld+json">{json.dumps(data)}</script></head>' \
           f'<body>{"x" * 20000}</body></html>'


def test_mediamarkt_own_vs_marketplace(cfg):
    url = "https://www.mediamarkt.es/es/product/_consola-sony-ps5-pro-1607133.html"
    r = cfg.retailer_for_url(url)
    own = parse_product_page(_jsonld_page("Consola - Sony PS5 Pro 2025, 2 TB", "899.00", "InStock", "MediaMarkt"), url, cfg, r)
    assert own.model == "pro" and evaluate(own, cfg).ok
    mkt = parse_product_page(_jsonld_page("Consola - Sony PS5 Pro 2025, 2 TB", "899.00", "InStock", "GamesPlanet SL"), url, cfg, r)
    assert not evaluate(mkt, cfg).ok and mkt.seller_status == TERCERO
    pre = parse_product_page(_jsonld_page("Consola - Sony PS5 Pro", 879, "PreOrder", "MediaMarkt"), url, cfg, r)
    assert pre.preorder and evaluate(pre, cfg).ok
    caro = parse_product_page(_jsonld_page("Consola - Sony PS5 Pro", 999, "InStock", "MediaMarkt"), url, cfg, r)
    assert not evaluate(caro, cfg).ok
    sin_dato = parse_product_page(_jsonld_page("Consola - Sony PS5 Pro", 899, "", "MediaMarkt"), url, cfg, r)
    assert sin_dato.available is None and not evaluate(sin_dato, cfg).ok


AMAZON_TMPL = """<html><head><title>Amazon.es: PlayStation 5 Pro</title></head><body>
<span id="productTitle"> Sony Consola PlayStation5 Pro - 2TB </span>
<div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">{price}</span></span></div>
<div id="availability"><span>{avail}</span></div>
<form><input type="hidden" id="merchantID" name="merchantID" value="{merchant}"></form>
<input id="add-to-cart-button" type="submit">
{pad}</body></html>"""


def test_amazon_buybox(cfg):
    url = "https://www.amazon.es/dp/B0FRYBZR91"
    r = cfg.retailer_for_url(url)
    from ps5_bot.config import Producto
    p = Producto(url=url, modelo="pro")
    page = AMAZON_TMPL.format(price="899,99 €", avail="En stock", merchant="A1AT7YVPFBWXBL", pad="x" * 20000)
    o = parse_product_page(page, url, cfg, r, p)
    assert (o.price, o.available, o.seller_status) == (899.99, True, TIENDA) and evaluate(o, cfg).ok

    page = AMAZON_TMPL.format(price="1.499,00 €", avail="En stock", merchant="A3XYZRESELLER", pad="")
    o = parse_product_page(page, url, cfg, r, p)
    assert o.seller_status == TERCERO and not evaluate(o, cfg).ok


def test_block_detection():
    assert looks_blocked(403, "")
    assert looks_blocked(200, "<html><title>Amazon.es</title><form action='/errors/validateCaptcha'>Captcha</form></html>")
    assert looks_blocked(200, "<title>Just a moment...</title>")
    assert not looks_blocked(200, "<title>PS5</title>" + "captcha " + "x" * 30000)


# --- estado / anti-duplicados ---------------------------------------------------

def test_state_dedupe(tmp_path):
    import time
    t0 = time.time()
    st = State(tmp_path / "s.json")
    assert st.should_notify("web:u", 899.99, 12, now=t0)
    st.mark_notified("web:u", 899.99, "t", now=t0)
    assert not st.should_notify("web:u", 899.99, 12, now=t0 + 1000)       # mismo precio
    assert st.should_notify("web:u", 879.0, 12, now=t0 + 1000)            # baja de precio
    assert st.should_notify("web:u", 899.99, 12, now=t0 + 13 * 3600)  # recordatorio
    st.mark_not_matching("web:u")
    assert st.should_notify("web:u", 899.99, 12, now=t0 + 1000)           # vuelve tras agotarse
    st.mark_notified("cm:x", 599.0, "t", now=t0)
    assert not st.should_notify("cm:x", 599.0, 12, now=t0 + 48 * 3600)  # chollos: una vez
    st.save()
    assert State(tmp_path / "s.json").notified["cm:x"]["price"] == 599.0


# --- notificaciones (servidor local de prueba) ------------------------------------

class _Recorder(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        _Recorder.calls.append((self.path, json.loads(body)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *a):
        pass


def test_notifiers_payload(cfg, monkeypatch):
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    srv = HTTPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        o = Offer("web", "web:u", "Consola PS5 Pro", "https://tienda.es/ps5", 899.99, "mediamarkt", "MediaMarkt",
                  True, "MediaMarkt", TIENDA, "pro")
        title, body = format_offer(o, cfg)
        assert "PS5 Pro" in title and "899,99 €" in title and "MediaMarkt" in title and "✅" in body
        assert NtfyNotifier("mi-tema", server=base).send(title, body, o.url)
        assert TelegramNotifier("TOKEN", "42", api_base=base).send(title, body, o.url)
    finally:
        srv.shutdown()
    (p1, ntfy), (p2, tg) = _Recorder.calls[-2:]
    assert ntfy["topic"] == "mi-tema" and ntfy["click"] == "https://tienda.es/ps5" and ntfy["priority"] == 5
    assert p2 == "/botTOKEN/sendMessage" and tg["chat_id"] == "42" and tg["parse_mode"] == "HTML"


class _Blocker(BaseHTTPRequestHandler):
    hits: list = []

    def do_GET(self):
        _Blocker.hits.append(self.path)
        if self.path == "/robots.txt":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"User-agent: *\nAllow: /\n")
            return
        self.send_response(403)
        self.end_headers()
        self.wfile.write(b"<title>Just a moment...</title>")

    def log_message(self, *a):
        pass


def test_fetcher_backs_off_after_block(monkeypatch):
    from ps5_bot.fetch import Fetcher
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    srv = HTTPServer(("127.0.0.1", 0), _Blocker)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        f = Fetcher("test", min_delay_per_host=0)
        assert f.get(base + "/a").state == "bloqueado"
        assert f.get(base + "/b").state == "bloqueado"     # no llega a pedirse
    finally:
        srv.shutdown()
    assert _Blocker.hits == ["/robots.txt", "/a"]
