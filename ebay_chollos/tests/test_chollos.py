"""Tests del bot de chollos de eBay. Simulan las respuestas de eBay y Telegram: no usan la red.

Ejecutar desde la carpeta ebay_chollos:
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import logging
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

import bot  # noqa: E402

# --------------------------------------------------------------------------- utilidades


def item(n, titulo, precio, envio="4.50", pct="99.2", score=532, pais="ES",
         condicion="Usado", cond_id="3000", imagen=True, moneda="EUR"):
    """Un itemSummary como los que devuelve la Browse API."""
    d = {
        "itemId": f"v1|{n}|0",
        "legacyItemId": str(n),
        "title": titulo,
        "price": {"value": f"{float(precio):.2f}", "currency": moneda},
        "itemWebUrl": f"https://www.ebay.es/itm/{n}",
        "condition": condicion,
        "conditionId": cond_id,
        "itemLocation": {"postalCode": "28***", "country": pais},
        "seller": {"username": "alguien", "feedbackPercentage": pct, "feedbackScore": score},
        "buyingOptions": ["FIXED_PRICE"],
    }
    if envio is not None:
        d["shippingOptions"] = [{"shippingCostType": "FIXED",
                                 "shippingCost": {"value": envio, "currency": "EUR"}}]
    if imagen:
        d["image"] = {"imageUrl": f"https://i.ebayimg.com/images/g/{n}/s-l500.jpg"}
    return d


def config_base(**cambios_busqueda):
    busqueda = {
        "nombre": "PS5 Slim (usada)",
        "consulta": "ps5 slim",
        "estado": "usado",
        "precio_min": 250,
        "precio_max": 550,
        "palabras_obligatorias": ["ps5|playstation 5", "slim"],
        "palabras_excluidas": ["digital"],
    }
    busqueda.update(cambios_busqueda)
    return bot.combinar_con_defaults({
        "ebay": {"client_id": "id-real", "client_secret": "secreto-real", "codigo_postal": "28001"},
        "telegram": {"token": "123:abc", "chat_id": "42"},
        "general": {"max_alertas_por_ciclo": 10},
        "por_defecto": {"margen_min_eur": 20, "margen_min_pct": 10, "comision_venta_pct": 13,
                        "envio_venta_eur": 5, "min_valoraciones": 10, "min_positivo_pct": 97,
                        "percentil": 40, "min_muestras": 8, "pais_articulo": "ES"},
        "palabras_excluidas": ["roto", "para piezas", "réplica", "no enciende", "bloqueado"],
        "busquedas": [busqueda],
    })


def busqueda_de(cfg):
    return bot.construir_busquedas(cfg)[0]


# 20 anuncios activos válidos con totales 400, 405, ..., 495 → p40 = 438,00 €
MUESTRA_ESTIMACION = (
    [item(9000 + i, f"PS5 Slim con lector #{i}", 400 + 5 * i, envio="0.00") for i in range(20)]
    + [item(9100, "PS5 Slim roto pantalla", 120, envio="0.00"),        # excluida: no cuenta
       item(9101, "Mando DualSense para PS5", 60, envio="0.00"),        # sin "slim": no cuenta
       item(9102, "PS5 Slim para piezas", 90, envio="0.00", cond_id="7000")]
)

RECIENTES = [
    item(1, "PlayStation 5 Slim con lector + 2 mandos", 300, envio="5.00"),   # chollo
    item(2, "PS5 Slim ROTO no da imagen", 100),                               # palabra excluida
    item(3, "PS5 Slim Digital 1TB", 280),                                     # excluida por búsqueda
    item(4, "Xbox Series X 1TB", 300),                                        # sin palabra obligatoria
    item(5, "PS5 Slim casi nueva", 300, score=3),                             # vendedor nuevo
    item(6, "PS5 Slim impecable", 480),                                       # margen insuficiente
    item(7, "PS5 Slim leer descripción", 260, cond_id="7000"),                # para piezas
]


class FakeEbayHttp:
    """Sustituye a bot.Http: responde como eBay según la URL y registra las llamadas."""

    def __init__(self, recientes=None, estimacion=None, fallar_consulta=None):
        self.recientes = RECIENTES if recientes is None else recientes
        self.estimacion = MUESTRA_ESTIMACION if estimacion is None else estimacion
        self.fallar_consulta = fallar_consulta
        self.tokens = 0
        self.busquedas = []      # (params, cabeceras)

    def pedir(self, metodo, url, cabeceras=None, cuerpo=None, nombre=""):
        if url == bot.EBAY_TOKEN_URL:
            self.tokens += 1
            assert metodo == "POST" and cabeceras["Authorization"].startswith("Basic ")
            assert b"grant_type=client_credentials" in cuerpo
            return {"access_token": f"tok{self.tokens}", "expires_in": 7200,
                    "token_type": "Application Access Token"}
        assert url.startswith(bot.EBAY_SEARCH_URL), url
        params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.busquedas.append((params, cabeceras))
        if self.fallar_consulta and params["q"] == self.fallar_consulta:
            raise bot.HttpError(500, '{"errors":[{"message":"Internal error"}]}', nombre)
        datos = self.recientes if "sort" in params else self.estimacion
        offset, limite = int(params.get("offset", 0)), int(params["limit"])
        return {"total": len(datos), "limit": limite, "offset": offset,
                "itemSummaries": datos[offset:offset + limite]}

    def de_estimacion(self):
        return [p for p, _ in self.busquedas if "sort" not in p]

    def recientes_pedidos(self):
        return [p for p, _ in self.busquedas if "sort" in p]


class FakeTelegram:
    def __init__(self, ok=True):
        self.ok = ok
        self.enviados = []

    def enviar_alerta(self, texto, imagen):
        self.enviados.append((texto, imagen))
        return self.ok


def crear_bot(cfg=None, http=None, telegram=None, simular=False, reloj=None, salida=None):
    cfg = cfg or config_base()
    http = http or FakeEbayHttp()
    reloj = reloj or (lambda: 1_800_000_000.0)
    ebay = bot.Ebay("id", "secreto", http, pais_entrega="ES", codigo_postal="28001", reloj=reloj)
    vistos = bot.Vistos(None, 14, reloj=reloj)
    cache = bot.CacheReventa(None, 6, reloj=reloj)
    salida = salida if salida is not None else (lambda texto: None)
    b = bot.Bot(bot.construir_busquedas(cfg), ebay, cfg["general"], vistos, cache,
                telegram=telegram, simular=simular, salida=salida)
    return b, http


# --------------------------------------------------------------------------- parseo


class TestParseo(unittest.TestCase):
    def test_anuncio_completo(self):
        a = bot.parsear_anuncio(item(123, "  Nintendo   Switch OLED ", 85, envio="4.50"))
        self.assertEqual(a.id, "v1|123|0")
        self.assertEqual(a.titulo, "Nintendo Switch OLED")
        self.assertEqual(a.precio, 85.0)
        self.assertEqual(a.envio, 4.5)
        self.assertEqual(a.total, 89.5)
        self.assertTrue(a.envio_incluido)
        self.assertEqual(a.url, "https://www.ebay.es/itm/123")
        self.assertEqual(a.imagen, "https://i.ebayimg.com/images/g/123/s-l500.jpg")
        self.assertEqual(a.estado, "Usado")
        self.assertEqual(a.estado_id, "3000")
        self.assertEqual(a.pais, "ES")
        self.assertEqual(a.valoraciones, 532)
        self.assertAlmostEqual(a.positivo_pct, 99.2)

    def test_elige_el_envio_mas_barato_e_ignora_los_calculados_sin_importe(self):
        datos = item(1, "PS5 Slim", 300)
        datos["shippingOptions"] = [
            {"shippingCostType": "FIXED", "shippingCost": {"value": "9.95", "currency": "EUR"}},
            {"shippingCostType": "CALCULATED"},
            {"shippingCostType": "FIXED", "shippingCost": {"value": "6.50", "currency": "EUR"}},
        ]
        self.assertEqual(bot.parsear_anuncio(datos).envio, 6.5)

    def test_sin_envio_queda_como_envio_no_incluido(self):
        a = bot.parsear_anuncio(item(1, "PS5 Slim", 300, envio=None))
        self.assertIsNone(a.envio)
        self.assertFalse(a.envio_incluido)
        self.assertEqual(a.total, 300.0)

    def test_envio_gratis(self):
        a = bot.parsear_anuncio(item(1, "PS5 Slim", 300, envio="0.00"))
        self.assertEqual(a.envio, 0.0)
        self.assertTrue(a.envio_incluido)

    def test_precio_en_otra_moneda_se_ignora(self):
        self.assertIsNone(bot.parsear_anuncio(item(1, "PS5 Slim", 300, moneda="GBP")))

    def test_sin_precio_o_sin_id_se_ignora(self):
        sin_precio = item(1, "PS5 Slim", 300)
        del sin_precio["price"]
        self.assertIsNone(bot.parsear_anuncio(sin_precio))
        sin_id = item(1, "PS5 Slim", 300)
        del sin_id["itemId"]
        self.assertIsNone(bot.parsear_anuncio(sin_id))

    def test_imagen_de_respaldo_y_vendedor_sin_datos(self):
        datos = item(1, "PS5 Slim", 300, imagen=False)
        datos["thumbnailImages"] = [{"imageUrl": "https://i.ebayimg.com/mini.jpg"}]
        del datos["seller"]
        a = bot.parsear_anuncio(datos)
        self.assertEqual(a.imagen, "https://i.ebayimg.com/mini.jpg")
        self.assertIsNone(a.valoraciones)
        self.assertIsNone(a.positivo_pct)
        self.assertIsNotNone(bot.motivo_vendedor(a, busqueda_de(config_base())))


# --------------------------------------------------------------------------- filtros


class TestFiltros(unittest.TestCase):
    def setUp(self):
        self.b = busqueda_de(config_base())

    def test_normalizar(self):
        self.assertEqual(bot.normalizar("¡Réplica NO-Funciona! Pokémon Ñu"), "replica no funciona pokemon nu")

    def test_excluidas_sin_tildes_y_sin_mayusculas(self):
        # En la config "réplica" lleva tilde; en el título no, y al revés.
        self.assertIn("replica", bot.motivo_palabras("PS5 Slim REPLICA china", self.b))
        b = busqueda_de(config_base(palabras_excluidas=["Defectuoso"]))
        self.assertIn("defectuoso", bot.motivo_palabras("PS5 Slim defectuóso", b))
        self.assertIn("no enciende", bot.motivo_palabras("PS5 slim NO ENCIENDE!!", self.b))

    def test_excluidas_globales_y_por_busqueda(self):
        self.assertIn("roto", bot.motivo_palabras("PS5 Slim roto", self.b))       # global
        self.assertIn("digital", bot.motivo_palabras("PS5 Slim Digital", self.b))  # de la búsqueda

    def test_palabra_completa_desbloqueado_no_es_bloqueado(self):
        self.assertIsNone(bot.motivo_palabras("PS5 Slim desbloqueada libre", self.b))
        self.assertIsNone(bot.motivo_palabras("PS5 Slim desbloqueado", self.b))
        self.assertIsNotNone(bot.motivo_palabras("PS5 Slim cuenta bloqueado", self.b))

    def test_obligatorias_con_alternativas(self):
        self.assertIsNone(bot.motivo_palabras("PS5 Slim 1TB", self.b))
        self.assertIsNone(bot.motivo_palabras("Sony PlayStation 5 Slim", self.b))
        self.assertIsNone(bot.motivo_palabras("PLAYSTATION-5 slim", self.b))
        self.assertIn("ps5|playstation 5", bot.motivo_palabras("Play Station Slim", self.b))
        self.assertIn("slim", bot.motivo_palabras("PS5 Fat 825GB", self.b))

    def test_obligatorias_como_texto_y_guiones(self):
        b = busqueda_de(config_base(palabras_obligatorias="1000xm5|wh1000xm5|1000 xm5"))
        self.assertIsNone(bot.motivo_palabras("Sony WH-1000XM5 negros", b))
        self.assertIsNone(bot.motivo_palabras("Sony WH1000XM5", b))
        self.assertIsNone(bot.motivo_palabras("Sony WH-1000 XM5", b))
        self.assertIsNotNone(bot.motivo_palabras("Sony WH-1000XM4", b))

    def test_filtro_vendedor(self):
        b = self.b
        self.assertIsNone(bot.motivo_vendedor(bot.parsear_anuncio(item(1, "x", 300, pct="99.0", score=50)), b))
        self.assertIn("valoraciones", bot.motivo_vendedor(bot.parsear_anuncio(item(1, "x", 300, score=9)), b))
        self.assertIn("positivo", bot.motivo_vendedor(bot.parsear_anuncio(item(1, "x", 300, pct="95.5")), b))

    def test_estado_para_piezas_se_descarta(self):
        a = bot.parsear_anuncio(item(1, "PS5 Slim", 300, cond_id="7000"))
        self.assertEqual(bot.motivo_descarte(a, self.b)[0], "para piezas")

    def test_construir_filtro(self):
        self.assertEqual(
            bot.construir_filtro(self.b, "ES"),
            "buyingOptions:{FIXED_PRICE},price:[250..550],priceCurrency:EUR,conditions:{USED},"
            "itemLocationCountry:ES,deliveryCountry:ES")
        self.assertIn("price:[250],", bot.construir_filtro(self.b, "ES", con_precio_max=False))
        b = busqueda_de(config_base(precio_min=None, precio_max=99.5, estado="NEW", pais_articulo=""))
        self.assertEqual(bot.construir_filtro(b),
                         "buyingOptions:{FIXED_PRICE},price:[..99.5],priceCurrency:EUR,conditions:{NEW}")


# --------------------------------------------------------------------------- percentil y margen


class TestPercentilYMargen(unittest.TestCase):
    def test_percentil(self):
        valores = [10, 1, 9, 2, 8, 3, 7, 4, 6, 5]   # desordenados a propósito
        self.assertAlmostEqual(bot.percentil(valores, 50), 5.5)
        self.assertAlmostEqual(bot.percentil(valores, 40), 4.6)
        self.assertEqual(bot.percentil(valores, 0), 1)
        self.assertEqual(bot.percentil(valores, 100), 10)
        self.assertEqual(bot.percentil([42.0], 40), 42.0)
        self.assertAlmostEqual(bot.percentil([400 + 5 * i for i in range(20)], 40), 438.0)
        with self.assertRaises(ValueError):
            bot.percentil([], 40)

    def test_calcular_margen(self):
        venta_neta, margen, pct = bot.calcular_margen(89.50, 140.0, 10, 0)
        self.assertEqual(venta_neta, 126.0)
        self.assertEqual(margen, 36.5)
        self.assertAlmostEqual(pct, 40.78, places=2)
        venta_neta, margen, pct = bot.calcular_margen(300, 438, 13, 5)   # 438 × 0,87 − 5
        self.assertEqual(venta_neta, 376.06)
        self.assertEqual(margen, 76.06)

    def test_umbrales_de_margen(self):
        b = busqueda_de(config_base(margen_min_eur=20, margen_min_pct=10))
        self.assertTrue(bot.es_chollo(20.0, 10.0, b))      # justo en el mínimo: sí
        self.assertFalse(bot.es_chollo(19.99, 50, b))      # pocos euros
        self.assertFalse(bot.es_chollo(80, 9.9, b))        # poco porcentaje
        _, margen, pct = bot.calcular_margen(200, 279.31, 13, 5)  # redondeo: 279,31 × 0,87 − 5 = 238,0
        self.assertEqual(margen, 38.0)


# --------------------------------------------------------------------------- formato del mensaje


class TestFormato(unittest.TestCase):
    def alerta(self, titulo="Sony PS5 Slim 1TB con lector + mando", envio="4.50", fuente="auto"):
        b = busqueda_de(config_base(comision_venta_pct=10, envio_venta_eur=0))
        a = bot.parsear_anuncio(item(123, titulo, 85, envio=envio))
        est = bot.Estimacion(140.0, fuente, muestras=37, percentil=40)
        venta, margen, pct = bot.calcular_margen(a.total, est.precio, b.comision_venta_pct, b.envio_venta_eur)
        return bot.Alerta(b, a, est, venta, margen, pct)

    def test_mensaje_completo(self):
        self.assertEqual(bot.formatear_alerta(self.alerta()), "\n".join([
            "🔥 <b>Chollo: PS5 Slim (usada)</b>",
            "Sony PS5 Slim 1TB con lector + mando",
            "💶 85,00 € + 4,50 € envío = 89,50 €",
            "📈 Reventa estimada: 140,00 € (auto, p40 de 37 anuncios)",
            "✅ Margen neto: +36,50 € (+41 %)",
            "📦 Usado · ES · Vendedor 99,2 % (532)",
            '<a href="https://www.ebay.es/itm/123">Ver en eBay</a>',
        ]))

    def test_escapa_html_del_titulo(self):
        texto = bot.formatear_alerta(self.alerta(titulo='PS5 <b>Slim</b> & "mando"'))
        self.assertIn('PS5 &lt;b&gt;Slim&lt;/b&gt; &amp; "mando"', texto)
        self.assertNotIn("<b>Slim", texto)

    def test_envio_no_incluido_gratis_y_reventa_manual(self):
        self.assertIn("💶 85,00 € + ⚠️ envío no incluido", bot.formatear_alerta(self.alerta(envio=None)))
        self.assertIn("💶 85,00 € + envío gratis = 85,00 €", bot.formatear_alerta(self.alerta(envio="0.00")))
        self.assertIn("📈 Reventa estimada: 140,00 € (manual)", bot.formatear_alerta(self.alerta(fuente="manual")))

    def test_importes_en_formato_espanol(self):
        self.assertEqual(bot.formatear_eur(85), "85,00 €")
        self.assertEqual(bot.formatear_eur(1234.5), "1.234,50 €")
        self.assertEqual(bot.formatear_eur(36.5, signo=True), "+36,50 €")
        self.assertEqual(bot.formatear_eur(-7.25, signo=True), "-7,25 €")
        self.assertEqual(bot.formatear_eur(-0.001, signo=True), "+0,00 €")
        self.assertEqual(bot.formatear_pct(40.78, signo=True), "+41 %")
        self.assertEqual(bot.formatear_pct(99.24, decimales=1), "99,2 %")
        self.assertEqual(bot.formatear_pct(100.0, decimales=1), "100 %")

    def test_texto_de_consola(self):
        texto = bot.html_a_texto(bot.formatear_alerta(self.alerta(titulo="Pack & caja")))
        self.assertIn("Pack & caja", texto)
        self.assertIn("🔗 Ver en eBay: https://www.ebay.es/itm/123", texto)
        self.assertNotIn("<b>", texto)


# --------------------------------------------------------------------------- ciclo completo y deduplicación


class TestCiclo(unittest.TestCase):
    def test_ciclo_simulado_detecta_solo_el_chollo(self):
        impresas = []
        b, http = crear_bot(simular=True, salida=impresas.append)
        alertas = b.ciclo()
        self.assertEqual([a.anuncio.id for a in alertas], ["v1|1|0"])
        alerta = alertas[0]
        self.assertEqual(alerta.estimacion.precio, 438.0)
        self.assertEqual(alerta.estimacion.muestras, 20)  # las 3 inválidas no cuentan
        self.assertEqual(alerta.margen, 71.06)           # 438 × 0,87 − 5 − 305
        self.assertEqual(len(impresas), 1)
        self.assertIn("Chollo: PS5 Slim (usada)", impresas[0])
        self.assertIn("+71,06 €", impresas[0])

    def test_peticiones_a_ebay(self):
        b, http = crear_bot(simular=True)
        b.ciclo()
        recientes, = http.recientes_pedidos()
        self.assertEqual(recientes["sort"], "newlyListed")
        self.assertEqual(recientes["limit"], "50")
        self.assertEqual(recientes["q"], "ps5 slim")
        self.assertIn("price:[250..550],priceCurrency:EUR", recientes["filter"])
        self.assertIn("conditions:{USED}", recientes["filter"])
        estimacion, = http.de_estimacion()
        self.assertEqual(estimacion["limit"], "200")
        self.assertIn("price:[250],", estimacion["filter"])   # mismos filtros, sin precio máximo
        cabeceras = http.busquedas[0][1]
        self.assertEqual(cabeceras["X-EBAY-C-MARKETPLACE-ID"], "EBAY_ES")
        self.assertEqual(cabeceras["Authorization"], "Bearer tok1")
        self.assertEqual(cabeceras["X-EBAY-C-ENDUSERCTX"], "contextualLocation=country%3DES%2Czip%3D28001")

    def test_no_repite_alertas_y_cachea_la_estimacion_y_el_token(self):
        telegram = FakeTelegram()
        b, http = crear_bot(telegram=telegram)
        self.assertEqual(len(b.ciclo()), 1)
        self.assertEqual(b.ciclo(), [])                 # ya avisado
        self.assertEqual(len(telegram.enviados), 1)
        self.assertEqual(len(http.de_estimacion()), 1)  # la estimación sale de la caché
        self.assertEqual(len(http.recientes_pedidos()), 2)
        self.assertEqual(http.tokens, 1)                # el token también se reutiliza
        texto, imagen = telegram.enviados[0]
        self.assertIn("Margen neto", texto)
        self.assertEqual(imagen, "https://i.ebayimg.com/images/g/1/s-l500.jpg")

    def test_si_telegram_falla_no_se_marca_como_visto(self):
        telegram = FakeTelegram(ok=False)
        b, _ = crear_bot(telegram=telegram)
        self.assertEqual(b.ciclo(), [])
        self.assertEqual(len(b.vistos), 0)
        telegram.ok = True
        self.assertEqual(len(b.ciclo()), 1)              # se reintenta en el siguiente ciclo

    def test_pocas_muestras_no_alerta(self):
        http = FakeEbayHttp(estimacion=MUESTRA_ESTIMACION[:5])
        b, _ = crear_bot(http=http, simular=True)
        self.assertEqual(b.ciclo(), [])
        self.assertEqual(b.ciclo(), [])
        self.assertEqual(len(http.de_estimacion()), 1)   # el resultado insuficiente también se cachea

    def test_precio_reventa_manual_no_consulta_estimacion(self):
        b, http = crear_bot(cfg=config_base(precio_reventa=420), simular=True)
        alertas = b.ciclo()
        self.assertEqual(len(alertas), 1)
        self.assertEqual(alertas[0].estimacion.fuente, "manual")
        self.assertEqual(http.de_estimacion(), [])

    def test_la_cache_caduca(self):
        ahora = [1_800_000_000.0]
        b, http = crear_bot(simular=True, reloj=lambda: ahora[0])
        b.ciclo()
        b.vistos.ids.clear()
        ahora[0] += 7 * 3600                             # caché de 6 h
        b.ciclo()
        self.assertEqual(len(http.de_estimacion()), 2)
        self.assertEqual(http.tokens, 2)                 # el token de 2 h también caducó

    def test_limite_de_alertas_por_ciclo_por_margen(self):
        cfg = config_base()
        cfg["general"]["max_alertas_por_ciclo"] = 2
        recientes = [item(1, "PS5 Slim A", 330), item(2, "PS5 Slim B", 290), item(3, "PS5 Slim C", 310)]
        telegram = FakeTelegram()
        b, _ = crear_bot(cfg=cfg, http=FakeEbayHttp(recientes=recientes), telegram=telegram)
        with self.assertLogs("chollos", "WARNING"):
            primeras = b.ciclo()
        self.assertEqual([a.anuncio.id for a in primeras], ["v1|2|0", "v1|3|0"])  # mayor margen primero
        self.assertEqual([a.anuncio.id for a in b.ciclo()], ["v1|1|0"])            # la que faltaba

    def test_mismo_anuncio_en_dos_busquedas_avisa_una_vez(self):
        cfg = config_base()
        otra = dict(cfg["busquedas"][0], nombre="PS5 Slim (otra)", consulta="playstation 5 slim")
        cfg["busquedas"].append(otra)
        b, _ = crear_bot(cfg=cfg, simular=True)
        self.assertEqual(len(b.ciclo()), 1)

    def test_una_busqueda_que_falla_no_tumba_las_demas(self):
        cfg = config_base()
        cfg["busquedas"].insert(0, dict(cfg["busquedas"][0], nombre="Rota", consulta="falla"))
        b, _ = crear_bot(cfg=cfg, http=FakeEbayHttp(fallar_consulta="falla"), simular=True)
        with self.assertLogs("chollos", "ERROR") as logs:
            alertas = b.ciclo()
        self.assertEqual(len(alertas), 1)
        self.assertTrue(any("«Rota»: la búsqueda falló" in m for m in logs.output))

    def test_error_inesperado_en_una_busqueda_tampoco(self):
        cfg = config_base()
        cfg["busquedas"].insert(0, dict(cfg["busquedas"][0], nombre="Rara", consulta="rara"))
        http = FakeEbayHttp()
        original = http.pedir

        def pedir(metodo, url, *args, **kwargs):
            if "q=rara" in url:
                return {"itemSummaries": "esto no es una lista", "total": "?"}
            return original(metodo, url, *args, **kwargs)
        http.pedir = pedir
        b, _ = crear_bot(cfg=cfg, http=http, simular=True)
        self.assertEqual(len(b.ciclo()), 1)


class TestVistos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ruta = Path(self.tmp.name) / "vistos.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_guarda_y_recupera(self):
        v = bot.Vistos(self.ruta, 14, reloj=lambda: 1000.0)
        v.marcar("v1|1|0")
        v.guardar()
        self.assertEqual(json.loads(self.ruta.read_text()), {"v1|1|0": 1000})
        self.assertIn("v1|1|0", bot.Vistos(self.ruta, 14))

    def test_olvida_los_de_mas_de_14_dias(self):
        dia = 86400
        ahora = [0.0]
        v = bot.Vistos(self.ruta, 14, reloj=lambda: ahora[0])
        v.marcar("viejo")
        ahora[0] = 10 * dia
        v.marcar("reciente")
        ahora[0] = 15 * dia
        self.assertEqual(v.purgar(), 1)
        self.assertNotIn("viejo", v)
        self.assertIn("reciente", v)

    def test_archivo_corrupto_no_rompe_nada(self):
        self.ruta.write_text("{esto no es json")
        with self.assertLogs("chollos", "WARNING"):
            v = bot.Vistos(self.ruta, 14)
        self.assertEqual(len(v), 0)

    def test_en_simulacion_no_escribe(self):
        self.ruta.write_text(json.dumps({"previo": 1}))
        v = bot.Vistos(self.ruta, 14, persistir=False)
        self.assertIn("previo", v)
        v.marcar("nuevo")
        v.guardar()
        self.assertEqual(json.loads(self.ruta.read_text()), {"previo": 1})

    def test_cache_de_reventa_persistente(self):
        ruta = Path(self.tmp.name) / "cache.json"
        c = bot.CacheReventa(ruta, 6, reloj=lambda: 5000.0)
        c.guardar("k", bot.Estimacion(123.4, "auto", muestras=30, percentil=40, creada=5000.0))
        est = bot.CacheReventa(ruta, 6, reloj=lambda: 5000.0 + 3600).obtener("k")
        self.assertEqual((est.precio, est.muestras, est.percentil), (123.4, 30, 40.0))
        self.assertIsNone(bot.CacheReventa(ruta, 6, reloj=lambda: 5000.0 + 7 * 3600).obtener("k"))


# --------------------------------------------------------------------------- Telegram


class FakeTelegramHttp:
    def __init__(self, fallar=()):
        self.fallar = set(fallar)
        self.llamadas = []

    def pedir(self, metodo, url, cabeceras=None, cuerpo=None, nombre=""):
        api = url.rsplit("/", 1)[1]
        self.llamadas.append((api, json.loads(cuerpo)))
        if api in self.fallar:
            raise bot.HttpError(400, '{"ok":false,"description":"Bad Request: wrong file identifier"}', nombre)
        return {"ok": True, "result": {}}


class TestTelegram(unittest.TestCase):
    def test_envia_foto_con_pie_en_html(self):
        http = FakeTelegramHttp()
        self.assertTrue(bot.Telegram("123:abc", 42, http).enviar_alerta("<b>hola</b>", "https://img/x.jpg"))
        (api, datos), = http.llamadas
        self.assertEqual(api, "sendPhoto")
        self.assertEqual(datos, {"chat_id": "42", "photo": "https://img/x.jpg",
                                 "caption": "<b>hola</b>", "parse_mode": "HTML"})

    def test_si_falla_la_foto_envia_mensaje(self):
        http = FakeTelegramHttp(fallar={"sendPhoto"})
        with self.assertLogs("chollos", "WARNING"):
            self.assertTrue(bot.Telegram("t", "42", http).enviar_alerta("texto", "https://img/x.jpg"))
        self.assertEqual([api for api, _ in http.llamadas], ["sendPhoto", "sendMessage"])
        self.assertEqual(http.llamadas[1][1]["parse_mode"], "HTML")

    def test_sin_imagen_envia_mensaje_directamente(self):
        http = FakeTelegramHttp()
        self.assertTrue(bot.Telegram("t", "42", http).enviar_alerta("texto", None))
        self.assertEqual([api for api, _ in http.llamadas], ["sendMessage"])

    def test_fallo_total_devuelve_false(self):
        http = FakeTelegramHttp(fallar={"sendPhoto", "sendMessage"})
        with self.assertLogs("chollos", "WARNING"):
            self.assertFalse(bot.Telegram("t", "42", http).enviar_alerta("texto", "https://img/x.jpg"))

    def test_ok_false_cuenta_como_fallo(self):
        class Http:
            def pedir(self, *a, **k):
                return {"ok": False, "description": "chat not found"}
        with self.assertLogs("chollos", "ERROR"):
            self.assertFalse(bot.Telegram("t", "42", Http()).enviar_mensaje("hola"))


# --------------------------------------------------------------------------- HTTP y eBay


class Respuesta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def error_http(codigo, cuerpo=b"", cabeceras=None):
    from email.message import Message
    hdrs = Message()
    for k, v in (cabeceras or {}).items():
        hdrs[k] = v
    return urllib.error.HTTPError("https://api.ebay.com/x", codigo, "error", hdrs, io.BytesIO(cuerpo))


class TestHttp(unittest.TestCase):
    def http(self, respuestas):
        cola = list(respuestas)
        esperas = []

        def abrir(peticion, timeout):
            r = cola.pop(0)
            if isinstance(r, Exception):
                raise r
            return Respuesta(r)
        return bot.Http(abrir=abrir, dormir=esperas.append, reintentos=3), esperas

    def test_reintenta_ante_429_respetando_retry_after(self):
        h, esperas = self.http([error_http(429, b'{"errors":[]}', {"Retry-After": "7"}), b'{"ok": 1}'])
        with self.assertLogs("chollos", "WARNING") as logs:
            self.assertEqual(h.pedir("GET", "https://api.ebay.com/x", nombre="prueba"), {"ok": 1})
        self.assertEqual(esperas, [7.0])
        self.assertTrue(any("HTTP 429" in m and '{"errors":[]}' in m for m in logs.output))

    def test_backoff_ante_5xx_y_error_de_red(self):
        h, esperas = self.http([error_http(503), urllib.error.URLError("sin conexión"), b"{}"])
        with self.assertLogs("chollos", "WARNING"):
            self.assertEqual(h.pedir("GET", "https://x"), {})
        self.assertEqual(len(esperas), 2)
        self.assertLess(esperas[0], esperas[1])          # espera creciente

    def test_error_4xx_no_se_reintenta_y_registra_el_cuerpo(self):
        h, esperas = self.http([error_http(400, b'{"errors":[{"message":"Invalid filter"}]}')])
        with self.assertLogs("chollos", "ERROR") as logs, self.assertRaises(bot.HttpError) as ctx:
            h.pedir("GET", "https://x", nombre="eBay «PS5»")
        self.assertEqual(ctx.exception.estado, 400)
        self.assertEqual(esperas, [])
        self.assertTrue(any("Invalid filter" in m for m in logs.output))

    def test_se_rinde_tras_los_reintentos(self):
        h, esperas = self.http([error_http(500)] * 4)
        with self.assertLogs("chollos", "WARNING"), self.assertRaises(bot.HttpError):
            h.pedir("GET", "https://x")
        self.assertEqual(len(esperas), 3)

    def test_no_registra_el_token_de_telegram(self):
        h, _ = self.http([error_http(401, b'{"ok":false}')])
        with self.assertLogs("chollos", "ERROR") as logs, self.assertRaises(bot.HttpError):
            h.pedir("POST", "https://api.telegram.org/bot123:SECRETO/sendMessage", nombre="Telegram sendMessage")
        self.assertFalse(any("SECRETO" in m for m in logs.output))


class TestEbay(unittest.TestCase):
    def test_401_renueva_el_token_y_reintenta(self):
        http = FakeEbayHttp()
        original = http.pedir
        primera = [True]

        def pedir(metodo, url, cabeceras=None, *args, **kwargs):
            if url.startswith(bot.EBAY_SEARCH_URL) and primera[0]:
                primera[0] = False
                raise bot.HttpError(401, "Invalid access token", "eBay")
            return original(metodo, url, cabeceras, *args, **kwargs)
        http.pedir = pedir
        ebay = bot.Ebay("id", "secreto", http)
        self.assertEqual(len(ebay.buscar("ps5", "f", 5, orden="newlyListed")), 5)
        self.assertEqual(http.tokens, 2)

    def test_credenciales_incorrectas(self):
        class Http:
            def pedir(self, *a, **k):
                raise bot.HttpError(401, '{"error":"invalid_client"}', "eBay OAuth")
        with self.assertRaises(bot.EbayAuthError) as ctx:
            bot.Ebay("id", "mal", Http()).token()
        self.assertIn("Production", str(ctx.exception))

    def test_pagina_hasta_el_limite(self):
        http = FakeEbayHttp(estimacion=[item(i, f"PS5 Slim {i}", 300) for i in range(450)])
        ebay = bot.Ebay("id", "secreto", http)
        self.assertEqual(len(ebay.buscar("ps5", "f", 450)), 450)
        self.assertEqual([p.get("offset", "0") for p in http.de_estimacion()], ["0", "200", "400"])
        self.assertEqual([p["limit"] for p in http.de_estimacion()], ["200", "200", "50"])


# --------------------------------------------------------------------------- configuración y CLI


class TestConfig(unittest.TestCase):
    def test_config_de_ejemplo_es_valida(self):
        cfg = bot.cargar_config(DIR / "config.example.json")
        errores, avisos = bot.validar_config(cfg, necesita_ebay=False, necesita_telegram=False)
        self.assertEqual((errores, avisos), ([], []))
        self.assertEqual(len(bot.construir_busquedas(cfg)), 9)
        # ...pero avisa de que las claves siguen siendo las de ejemplo
        errores, _ = bot.validar_config(cfg)
        self.assertTrue(any("ebay.client_id sigue con el valor de ejemplo" in e for e in errores))

    def test_falta_telegram_token(self):
        cfg = config_base()
        cfg["telegram"]["token"] = ""
        errores, _ = bot.validar_config(cfg)
        self.assertIn("falta telegram.token", errores)
        # en --simular no hace falta Telegram
        self.assertEqual(bot.validar_config(cfg, necesita_telegram=False)[0], [])

    def test_errores_utiles_en_busquedas(self):
        cfg = config_base(estado="seminuevo", precio_min=600, precio_max=500, percentil=140)
        errores, _ = bot.validar_config(cfg)
        texto = "\n".join(errores)
        self.assertIn("«estado» debe ser \"nuevo\" o \"usado\"", texto)
        self.assertIn("precio_min (600) es mayor que precio_max (500)", texto)
        self.assertIn("percentil debe ser como máximo 100", texto)

    def test_avisa_de_claves_mal_escritas(self):
        cfg = config_base(margen_min_euros=30)
        errores, avisos = bot.validar_config(cfg)
        self.assertEqual(errores, [])
        self.assertTrue(any("margen_min_euros" in a and "margen_min_eur" in a for a in avisos))

    def test_valores_por_busqueda_sobrescriben_los_globales(self):
        b = busqueda_de(config_base(margen_min_eur=50, comision_venta_pct=0))
        self.assertEqual((b.margen_min_eur, b.comision_venta_pct, b.margen_min_pct), (50, 0, 10))

    def test_busqueda_inactiva(self):
        cfg = config_base()
        cfg["busquedas"].append(dict(cfg["busquedas"][0], nombre="Pausada", activa=False))
        self.assertEqual([b.nombre for b in bot.construir_busquedas(cfg)], ["PS5 Slim (usada)"])

    def test_archivo_inexistente_o_json_roto(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(bot.ConfigError) as ctx:
                bot.cargar_config(Path(tmp) / "config.json")
            self.assertIn("No encuentro", str(ctx.exception))
            roto = Path(tmp) / "config.json"
            roto.write_text('{\n  "ebay": {,}\n}')
            with self.assertRaises(bot.ConfigError) as ctx:
                bot.cargar_config(roto)
            self.assertIn("línea 2", str(ctx.exception))


class TestLineaDeComandos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ruta = Path(self.tmp.name) / "config.json"

    def tearDown(self):
        self.tmp.cleanup()

    def escribir(self, cfg):
        self.ruta.write_text(json.dumps(cfg), encoding="utf-8")

    def test_config_inexistente_sale_con_codigo_2(self):
        with self.assertLogs("chollos", "ERROR"):
            self.assertEqual(bot.main(["--config", str(self.ruta), "--una-vez"]), 2)

    def test_mensaje_util_si_falta_el_token(self):
        cfg = config_base()
        cfg["telegram"]["token"] = ""
        self.escribir(cfg)
        with self.assertLogs("chollos", "ERROR") as logs:
            self.assertEqual(bot.main(["--config", str(self.ruta), "--una-vez"]), 2)
        self.assertTrue(any("falta telegram.token" in m for m in logs.output))

    def test_prueba_telegram(self):
        self.escribir(config_base())
        with mock.patch.object(bot.Telegram, "enviar_mensaje", return_value=True) as enviar, \
                self.assertLogs("chollos", "INFO"):
            self.assertEqual(bot.main(["--config", str(self.ruta), "--prueba-telegram"]), 0)
        self.assertIn("funciona", enviar.call_args[0][0])

    def test_una_vez_simulando_de_principio_a_fin(self):
        cfg = config_base()
        cfg["telegram"] = {}
        self.escribir(cfg)
        fake = FakeEbayHttp()
        salida = io.StringIO()
        with mock.patch.object(bot.Http, "pedir", lambda self, *a, **k: fake.pedir(*a, **k)), \
                mock.patch("sys.stdout", salida), self.assertLogs("chollos", "INFO"):
            self.assertEqual(bot.main(["--config", str(self.ruta), "--una-vez", "--simular"]), 0)
        self.assertIn("Chollo: PS5 Slim (usada)", salida.getvalue())
        self.assertFalse((Path(self.tmp.name) / "vistos.json").exists())       # simulando no se guarda
        self.assertTrue((Path(self.tmp.name) / "cache_reventa.json").exists())  # la estimación sí

    def test_ctrl_c_sale_limpiamente(self):
        self.escribir(config_base())
        with mock.patch.object(bot.Ebay, "token", return_value="tok"), \
                mock.patch.object(bot.Bot, "ciclo", side_effect=KeyboardInterrupt), \
                mock.patch("signal.signal"), self.assertLogs("chollos", "INFO") as logs:
            self.assertEqual(bot.main(["--config", str(self.ruta)]), 0)
        self.assertTrue(any("Detenido" in m for m in logs.output))


if __name__ == "__main__":
    logging.basicConfig(level=logging.CRITICAL)
    unittest.main()
