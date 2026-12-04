# 🔥 Bot de chollos de eBay → Telegram

Vigila los anuncios nuevos de **eBay España** (electrónica de segunda mano y cartas coleccionables
selladas), estima a cuánto podrías **revender** cada artículo, calcula el **margen neto** y te avisa
por **Telegram** solo cuando el margen supera tu mínimo.

> **No compra nada.** Solo avisa. La decisión y la compra son tuyas, a mano.

```
🔥 Chollo: PS5 Slim con lector (usada)
Sony PlayStation 5 Slim 1TB con lector + mando
💶 285,00 € + 4,50 € envío = 289,50 €
📈 Reventa estimada: 420,00 € (auto, p40 de 37 anuncios)
✅ Margen neto: +70,90 € (+24 %)
📦 Usado · ES · Vendedor 99,2 % (532)
Ver en eBay
```

- Usa la **API oficial de eBay** (Browse API). No hace *scraping*.
- Está escrito en Python 3.10+ y usa **solo la biblioteca estándar**: no hay que instalar nada con `pip`.
- Toda la configuración está en `config.json`.

---

## Índice

1. [Cómo decide si algo es un chollo](#1-cómo-decide-si-algo-es-un-chollo)
2. [Prueba en 5 minutos con `--simular`](#2-prueba-en-5-minutos-con---simular)
3. [Claves de eBay](#3-claves-de-ebay-developerebaycom)
4. [Bot de Telegram y tu chat_id](#4-bot-de-telegram-y-tu-chat_id)
5. [Configuración (`config.json`)](#5-configuración-configjson)
6. [Márgenes y comisiones según dónde revendas](#6-márgenes-y-comisiones-según-dónde-revendas)
7. [Funcionando 24/7 en una Raspberry Pi o un VPS](#7-funcionando-247-en-una-raspberry-pi-o-un-vps)
8. [Línea de comandos, archivos y tests](#8-línea-de-comandos-archivos-y-tests)
9. [Avisos importantes](#9-avisos-importantes)

---

## 1. Cómo decide si algo es un chollo

En cada ciclo (por defecto, cada 5 minutos) y para cada búsqueda:

1. **Pide a eBay los anuncios más recientes** (`sort=newlyListed`) de precio fijo
   (`buyingOptions:{FIXED_PRICE}`), en tu rango de precio (`price:[min..max]`, en EUR) y en el estado
   indicado (`conditions:{NEW}` o `{USED}`). Opcionalmente, solo los ubicados en un país.
2. **Normaliza cada anuncio**: precio, envío más barato (si no viene, lo marca como
   «⚠️ envío no incluido» y usa solo el precio), total, estado, país y valoraciones del vendedor.
3. **Filtra**:
   - **palabras excluidas** (globales y de la búsqueda) y **palabras obligatorias**. Se comparan sin
     tildes, sin mayúsculas y como palabras completas: «bloqueado» no descarta «desbloqueado».
   - **vendedores** con pocas valoraciones o con bajo porcentaje de valoraciones positivas.
   - anuncios con el estado «para piezas o no funciona».
4. **Estima el precio de reventa**:
   - si la búsqueda tiene `precio_reventa`, usa ese valor;
   - si no, pide hasta 200 anuncios activos de la misma búsqueda, con los mismos filtros pero sin
     precio máximo, les aplica los mismos filtros de palabras y toma el **percentil 40** del precio
     total. Queda un poco por debajo de la mediana, para ser prudente. Si hay menos de 8 muestras
     válidas, **no avisa**. Este valor se guarda 6 horas para no gastar llamadas.
5. **Calcula el margen**:

   ```
   venta_neta = precio_reventa × (1 − comision_venta_pct / 100) − envio_venta_eur
   margen     = venta_neta − total_compra
   margen %   = margen / total_compra × 100
   ```

   Avisa solo si `margen ≥ margen_min_eur` **y** `margen % ≥ margen_min_pct`.
6. **No repite avisos**: guarda en `vistos.json` los anuncios ya avisados y los olvida a los 14 días.
   Envía como mucho 10 alertas por ciclo, empezando por las de mayor margen. Las que no caben se
   envían en el ciclo siguiente.

Si una búsqueda falla (eBay caído, un 429, un error de red…), el bot lo registra, reintenta con
esperas crecientes y sigue con las demás búsquedas.

---

## 2. Prueba en 5 minutos con `--simular`

Necesitas las claves de eBay ([sección 3](#3-claves-de-ebay-developerebaycom)). Para simular no hace
falta Telegram.

```bash
cd ebay_chollos
cp config.example.json config.json
nano config.json                            # rellena ebay.client_id y ebay.client_secret

python3 bot.py --simular --una-vez          # un ciclo; las alertas salen por pantalla
python3 bot.py --simular --una-vez --debug  # y además, por qué se descarta cada anuncio
```

Para cada búsqueda verás un resumen como este:

```
«PS5 Slim con lector (usada)»: 50 anuncios, 9 candidatos, 0 chollos · reventa 412,00 € (auto p40 de 61)
· mejor margen +8,40 € (+3 %) · descartes: 22 palabra excluida, 14 sin palabra obligatoria, 5 vendedor
```

- Si hoy no hay chollos y quieres ver cómo quedan las alertas, pon **temporalmente**
  `"margen_min_eur": -9999` y `"margen_min_pct": -9999` en `por_defecto`. Así verás todo lo que pasa
  los filtros (máximo 10 alertas por ciclo).
- `--simular` lee `vistos.json` pero no lo modifica, así que puedes repetir la prueba todas las veces
  que quieras. La estimación de reventa sí se guarda en `cache_reventa.json`. Si cambias los filtros
  de una búsqueda, se vuelve a calcular sola.
- Si ves «sin estimación fiable de reventa», hay pocos anuncios comparables. Amplía el rango de
  precio, quita `pais_articulo` o pon un `precio_reventa` manual.

Cuando te convenzan los filtros, rellena `telegram` ([sección 4](#4-bot-de-telegram-y-tu-chat_id)) y:

```bash
python3 bot.py --prueba-telegram    # te llega un mensaje de prueba
python3 bot.py                      # se queda vigilando (Ctrl+C para salir)
```

---

## 3. Claves de eBay (developer.ebay.com)

1. Crea una cuenta gratuita en <https://developer.ebay.com> (*Join*/*Register*). La activación puede
   tardar un poco.
2. Ve a **Application Keys** (*Hi, usuario → Application Keys*) y crea un keyset de **Production**
   (no Sandbox: Sandbox solo tiene datos de prueba). Ponle cualquier nombre, por ejemplo
   «chollos-bot».
3. Copia estas dos claves a `config.json`:

   | En eBay | En `config.json` |
   |---|---|
   | **App ID (Client ID)** | `ebay.client_id` |
   | **Cert ID (Client Secret)** | `ebay.client_secret` |

   El *Dev ID* no hace falta. El bot obtiene solo el token OAuth (*client credentials*, scope
   `https://api.ebay.com/oauth/api_scope`) y lo reutiliza hasta que caduca. No necesitas iniciar
   sesión con tu cuenta de comprador.
4. **Notificaciones de borrado de cuentas (Marketplace Account Deletion).** Para activar las claves
   de Production, eBay te pide una de estas dos cosas:
   - configurar un *endpoint* HTTPS que reciba los avisos de cuentas borradas, o
   - **solicitar la exención** porque no guardas datos personales de usuarios de eBay. Es lo
     adecuado para este bot: solo guarda en tu equipo IDs de anuncios (`vistos.json`) y precios
     estimados (`cache_reventa.json`), nunca nombres de vendedores ni compradores.

   Lo encontrarás en la página de *Alerts & Notifications* / *Marketplace Account Deletion* de tu
   cuenta de desarrollador. Hasta que lo resuelvas, el keyset de Production aparece desactivado.
5. **Límite de llamadas.** La Browse API permite por defecto unas 5.000 llamadas al día. Al arrancar,
   el bot calcula cuántas va a hacer: con las 9 búsquedas de ejemplo cada 5 minutos son unas 2.600,
   más las de estimación. Si añades muchas búsquedas, sube `intervalo_minutos`.

Opcional: `ebay.codigo_postal` hace que eBay calcule los envíos con tarifa calculada hasta tu código
postal (cabecera `X-EBAY-C-ENDUSERCTX`). `ebay.pais_entrega` (`"ES"`) limita los resultados a anuncios
que envían a España.

---

## 4. Bot de Telegram y tu chat_id

1. En Telegram, abre **@BotFather**, envía `/newbot`, elige un nombre y un usuario acabado en `bot`.
   Te dará un **token** como `123456789:AAH...`. Ponlo en `telegram.token`.
2. Abre el chat con tu bot nuevo y **envíale cualquier mensaje**. Es necesario: un bot no puede
   escribirte si tú no le has hablado antes.
3. Abre en el navegador `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` y busca
   `"chat":{"id":123456789,...}`. Ese número es tu **chat_id**: ponlo en `telegram.chat_id`.
   Para un grupo, añade el bot al grupo, escribe algo y usa el id que sale (empieza por `-`).
4. Comprueba que funciona: `python3 bot.py --prueba-telegram`.

Las alertas se envían con `sendPhoto` (foto del anuncio y texto en HTML). Si la foto falla, se envían
como mensaje de texto con `sendMessage`.

---

## 5. Configuración (`config.json`)

Copia `config.example.json` como `config.json`. JSON no admite comentarios: las claves que empiezan
por `_` se ignoran y puedes usarlas como notas. Al arrancar se valida todo. Si algo está mal, verás
mensajes como `falta telegram.token` o `clave desconocida «margen_min_euros»… ¿Querías decir
«margen_min_eur»?`.

### `general`

| Clave | Por defecto | Qué hace |
|---|---|---|
| `intervalo_minutos` | 5 | Cada cuánto se repite el ciclo |
| `max_alertas_por_ciclo` | 10 | Tope de alertas por ciclo (primero las de mayor margen) |
| `anuncios_por_busqueda` | 50 | Anuncios recientes que se revisan por búsqueda (máx. 200) |
| `anuncios_estimacion` | 200 | Anuncios activos para estimar la reventa |
| `cache_reventa_horas` | 6 | Cuánto dura la estimación automática antes de recalcularla |
| `dias_recordar_vistos` | 14 | Días que se recuerda un anuncio ya avisado |
| `archivo_vistos`, `archivo_cache` | `vistos.json`, `cache_reventa.json` | Rutas relativas a `config.json` |

### `por_defecto` (y se pueden cambiar en cada búsqueda)

| Clave | Ejemplo | Qué hace |
|---|---|---|
| `margen_min_eur` | 25 | Margen neto mínimo en euros |
| `margen_min_pct` | 15 | Margen mínimo en % sobre el total de compra |
| `comision_venta_pct` | 13 | Comisión de la plataforma donde revendes |
| `envio_venta_eur` | 5 | Lo que te cuesta a ti enviar al revender (y el embalaje) |
| `min_valoraciones` | 10 | Valoraciones mínimas del vendedor |
| `min_positivo_pct` | 97 | % positivo mínimo del vendedor |
| `percentil` | 40 | Percentil de los anuncios activos que se toma como precio de reventa |
| `min_muestras` | 8 | Anuncios válidos mínimos para fiarse de la estimación |
| `pais_articulo` | `"ES"` | Solo artículos ubicados en ese país (`itemLocationCountry`); `""` para no filtrar |

### `palabras_excluidas` (globales)

Se aplican a todas las búsquedas: `roto`, `para piezas`, `no enciende`, `icloud`, `caja vacia`,
`replica`, `proxy`, `fake`… Puedes escribirlas con o sin tildes. Cada entrada es una palabra o frase
completa: «roto» no descarta «rota», así que añade también las variantes que quieras.

- `abierto`, `abierta` y `opened` están en las búsquedas de **cartas selladas**, no en la lista
  global, porque en la electrónica usada «abierto a ofertas» es muy habitual.
- `icloud` descarta también los anuncios que dicen «libre de iCloud». Es lo prudente, pero puedes
  quitarlo de la lista global y dejar solo `bloqueado`.

### `busquedas`

```json
{
  "nombre": "PS5 Slim con lector (usada)",
  "consulta": "ps5 slim",
  "estado": "usado",
  "precio_min": 250,
  "precio_max": 550,
  "palabras_obligatorias": ["ps5|playstation 5", "slim"],
  "palabras_excluidas": ["digital", "pro", "solo lector"],
  "precio_reventa": null,
  "margen_min_eur": 40
}
```

| Clave | Qué hace |
|---|---|
| `nombre` | Cómo aparece en la alerta (único) |
| `consulta` | Lo que se busca en eBay |
| `estado` | `"nuevo"` o `"usado"` (también vale `NEW`/`USED`) |
| `precio_min`, `precio_max` | Rango de precio del artículo (sin envío) |
| `palabras_obligatorias` | Todas deben aparecer en el título. Las alternativas se separan con `\|`: `"ps5\|playstation 5"` |
| `palabras_excluidas` | Se suman a las globales |
| `precio_reventa` | Precio de reventa manual. Si lo pones, no se estima automáticamente |
| `categoria` | (Opcional) id de categoría de eBay (`category_ids`) |
| `activa` | `false` para pausarla sin borrarla |
| cualquier clave de `por_defecto` | Cambia ese valor solo en esta búsqueda |

**Consejos para que la estimación tenga sentido:**

- **Una búsqueda por producto, edición y estado.** «PS5 Slim con lector usada» y «PS5 Slim digital
  usada» valen distinto. Si las mezclas, el percentil no significa nada.
- **Ajusta el rango de precio** para quitar accesorios (fundas, mandos sueltos, cajas vacías) y
  anuncios absurdos. `precio_min` también se aplica a la estimación; `precio_max`, no.
- Para las cartas, el idioma importa. Las búsquedas de ejemplo excluyen las ediciones japonesa,
  coreana y china, y las versiones *Pokémon Center*. La edición en español se llama distinto
  («Caja de Entrenador Élite»): si te interesa, créale su propia búsqueda.
- Los rangos de `config.example.json` son **orientativos**. Revísalos con `--simular` antes de
  fiarte.

---

## 6. Márgenes y comisiones según dónde revendas

`comision_venta_pct` y `envio_venta_eur` dependen de dónde revendas. Puedes ponerlos en `por_defecto`
o en cada búsqueda (por ejemplo, la electrónica en eBay y las cartas en Wallapop). **Las tarifas
cambian a menudo: comprueba las vigentes en cada plataforma.** Estos son puntos de partida
razonables:

| Revendes en… | `comision_venta_pct` | `envio_venta_eur` | Notas |
|---|---|---|---|
| **eBay** | El % que te cobre eBay en tu categoría y tipo de cuenta (particular o profesional). El ejemplo usa 13 como valor prudente | Lo que pagas tú por enviar si ofreces envío gratis, y si no, solo el embalaje | Es la misma fuente de la estimación, así que el precio estimado es el más realista |
| **Wallapop** | Si la comisión del envío protegido la paga el comprador, 0 | 0 si el envío lo paga el comprador (+1–2 € de embalaje) | Los precios suelen ser más bajos que en eBay: baja `percentil` (p. ej. 30) o usa `precio_reventa` manual |
| **Vinted** | 0 para particulares si la protección la paga el comprador | 0 si el envío lo paga el comprador | Comprueba que la categoría está permitida. Mejor para cartas que para electrónica |

Sobre los márgenes mínimos:

- **Electrónica usada**: deja colchón para lo que pueda salir mal (batería gastada, un píxel muerto,
  una devolución). Pide más margen a lo caro, como en el ejemplo del iPhone (`margen_min_eur: 40`).
- **Cartas selladas**: los productos reprecintados son un fraude habitual. Revisa fotos, precinto y
  vendedor antes de comprar. En productos baratos (booster bundle) un margen en euros más bajo puede
  tener sentido, pero no bajes el %.
- Con `percentil` más bajo (30–35) la estimación es más conservadora y avisa menos; más alto (50) es
  más optimista y avisa más.

---

## 7. Funcionando 24/7 en una Raspberry Pi o un VPS

Sirve cualquier Linux con Python 3.10 o superior (Raspberry Pi OS Bookworm ya lo trae; compruébalo con
`python3 --version`).

```bash
git clone <url-de-este-repositorio> ~/ps5-bot      # o copia la carpeta ebay_chollos con scp
cd ~/ps5-bot/ebay_chollos
cp config.example.json config.json && nano config.json
chmod 600 config.json                              # contiene tus claves
python3 bot.py --prueba-telegram && python3 bot.py --simular --una-vez
```

Crea el servicio `/etc/systemd/system/chollos-ebay.service` (cambia `pi` y las rutas por tu usuario):

```ini
[Unit]
Description=Bot de chollos de eBay a Telegram
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/ps5-bot/ebay_chollos
ExecStart=/usr/bin/python3 /home/pi/ps5-bot/ebay_chollos/bot.py
Restart=on-failure
RestartSec=60
# Código 2 = error en config.json o claves de eBay rechazadas: no tiene sentido reintentar
RestartPreventExitStatus=2
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now chollos-ebay     # arranca ahora y en cada reinicio
journalctl -u chollos-ebay -f                # ver el log en directo
sudo systemctl restart chollos-ebay          # tras editar config.json
```

`systemctl stop` detiene el bot limpiamente, igual que Ctrl+C. Si eBay o la red fallan al arrancar
(por ejemplo, la Raspberry aún no tiene red), el bot no se para: lo vuelve a intentar en cada ciclo.

---

## 8. Línea de comandos, archivos y tests

| Comando | Qué hace |
|---|---|
| `python3 bot.py` | Bucle continuo |
| `python3 bot.py --una-vez` | Un solo ciclo |
| `python3 bot.py --simular` | No envía nada a Telegram: imprime las alertas en la consola |
| `python3 bot.py --prueba-telegram` | Envía un mensaje de prueba y sale |
| `--debug` | Explica por qué se descarta cada anuncio (combínalo con `--simular`) |
| `--config ruta/config.json` | Usa otro archivo de configuración |

Archivos que crea el bot junto a `config.json` (están en `.gitignore`):

- `vistos.json`: IDs de anuncios ya avisados y cuándo. Bórralo si quieres que vuelva a avisar de todo.
- `cache_reventa.json`: estimaciones automáticas de reventa. Bórralo para forzar que se recalculen.

Tests (sin red: simulan las respuestas de eBay y Telegram):

```bash
cd ebay_chollos
python3 -m unittest discover -s tests -v
```

---

## 9. Avisos importantes

- **No lo uses para comprar automáticamente** ni para saltarte límites de compra (unidades por
  cliente, colas, reservas…). Está hecho para avisarte, y compras tú a mano, como cualquier otro
  comprador. Respeta también las condiciones de uso de la API de eBay.
- **La estimación sale de anuncios activos, no de ventas reales.** Lo que alguien *pide* no es lo
  que se *paga*. Antes de comprar, compruébalo a mano: en eBay, con el filtro «Artículos vendidos»;
  y mira también Wallapop o Vinted si vas a revender allí. Un anuncio que parece chollo puede ser una
  estafa, un error del vendedor o un producto distinto al que crees: lee la descripción y las fotos.
- **Fiscalidad.** Si revendes de forma habitual y con ánimo de lucro, Hacienda puede considerarlo una
  **actividad económica** (alta censal, IRPF, IVA…). Además, por la normativa DAC7, plataformas como
  eBay, Wallapop o Vinted informan a Hacienda de los vendedores que superan 30 ventas o 2.000 € al
  año. Consulta a un asesor si vas en serio.
