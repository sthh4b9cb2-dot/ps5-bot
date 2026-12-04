# 🎮 Bot de avisos PS5 y Xbox Series X|S a precio oficial

> En la carpeta [`ebay_chollos/`](ebay_chollos/README.md) hay otro bot, independiente de este: avisa por
> Telegram de chollos en eBay España (electrónica usada y cartas selladas) para revenderlos.

Te manda una notificación al móvil (Telegram o ntfy) cuando una **PS5**, una **Xbox Series X** o una **Xbox Series S** nueva sale a la venta:

- en una **gran tienda española**: Amazon.es, MediaMarkt, El Corte Inglés, Fnac, PcComponentes, Carrefour, GAME, Alcampo o Microsoft Store (todas envían a España),
- **vendida por la propia tienda**, no por un vendedor externo del marketplace,
- a **precio oficial (PVP) o por debajo**.

| Modelo | PVP en España |
|---|---|
| PS5 con lector | 649,99 € (desde el 2-abr-2026) |
| PS5 Digital Edition | 599,99 € |
| PS5 Pro | 899,99 € |
| Xbox Series X (1 TB, con lector) | 799,99 € (desde el 1-ago-2026) |
| Xbox Series X Digital (1 TB) | 749,99 € |
| Xbox Series S 512 GB | 499,99 € (desde el 1-ago-2026) |
| Xbox Series S 1 TB | 599,99 € |

La Xbox Series X 2 TB Galaxy Black se compara con el PVP de la Series X normal: solo avisa si
cuesta 799,99 € o menos. Si un anuncio de Series S no indica la capacidad, se compara con el PVP de
la de 512 GB. Estos precios se cambian en `config.yaml` si Sony o Microsoft los modifican.

---

## Cómo encuentra las ofertas

**1. Chollometro (fuente principal).** Lee cada pocos minutos los feeds RSS públicos de Chollometro.
Cada chollo indica la tienda y el precio, y casi siempre se publica a los pocos minutos de que
aparezca la oferta. Esta fuente funciona desde cualquier sitio.

**2. Fichas de producto de las tiendas.** Revisa cada 10 minutos las fichas de consolas que pongas en
`config.yaml`. Así detecta reposiciones aunque nadie las publique. En cada ficha comprueba:
- el **precio** y el **stock** (también las reservas),
- **quién vende**: en Amazon, que la caja de compra sea de Amazon.es (id de vendedor `A1AT7YVPFBWXBL`);
  en las demás tiendas, el vendedor que figura en los datos de la ficha o el texto «Vendido por…».

> ⚠️ Muchas tiendas usan protección anti-bot (Cloudflare, Akamai…) que bloquea a los servidores.
> El bot **no intenta saltarse esos bloqueos**. Cuando una tienda le bloquea, la deja en paz durante
> una hora y sigue con las demás, y Chollometro sigue cubriendo esa tienda. Desde una conexión
> doméstica (tu PC, una Raspberry Pi o un NAS) se pueden leer bastantes más fichas que desde
> GitHub Actions. Ejecuta `python -m ps5_bot --check` para ver qué fichas se pueden leer desde tu conexión.

### Reglas para avisar

Solo te avisa si se cumplen todas estas condiciones:

1. La tienda está en la lista `tiendas` de `config.yaml`.
2. Es una consola nueva de las vigiladas. Se descartan mandos, juegos, lectores, fundas, tarjetas de
   expansión, PS Portal, VR2, segunda mano e importaciones (KSA, Nordic, EE. UU.…).
3. El precio es igual o menor que el PVP del modelo. Las **reacondicionadas** también avisan (con ♻️)
   si cuestan como mucho el PVP de la nueva; ajústalo en `reacondicionados.precio_max_ratio`.
   Un pack (consola + juego) cuenta si cuesta
   lo mismo que la consola sola.
4. Hay stock o se puede reservar.
5. El vendedor es la propia tienda. Si la vende un tercero, la oferta se descarta siempre.
   Si no se puede saber quién la vende, depende de `vendedor_no_confirmado`:
   - `avisar` (opción por defecto): te avisa con un ⚠️ para que lo compruebes tú.
   - `ignorar`: no te avisa.

No te avisa dos veces de lo mismo. Te vuelve a avisar si baja el precio, si la consola se agota y
vuelve a haber stock, o cada 12 h mientras siga disponible en una ficha (`renotificar_horas`).

Ejemplo de aviso:

```
🎮 PS5 Pro a 899,99 € en MediaMarkt
Consola - Sony PS5 Pro 2025, 2 TB SSD...
💶 Precio: 899,99 € (PVP 899,99 €)
🏪 Vendido por: MediaMarkt ✅
📦 Disponible
🔎 Fuente: ficha de la tienda
👉 Abrir oferta
```

---

## 1) Configurar las notificaciones del móvil

Elige una de las dos opciones, o las dos.

### Opción A — ntfy (la más fácil, sin cuenta)
1. Instala la app **ntfy** ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy) / [iPhone](https://apps.apple.com/app/ntfy/id1625396347)).
2. Pulsa **+** y suscríbete a un tema con un nombre largo e imposible de adivinar, por ejemplo
   `ps5-avisos-k3j9x7q2m`. Cualquiera que conozca el nombre puede leer los avisos.
3. Guarda ese nombre como `NTFY_TOPIC`.

### Opción B — Telegram
1. En Telegram, habla con **@BotFather**, envía `/newbot` y copia el **token** → `TELEGRAM_BOT_TOKEN`.
2. Abre el chat con tu bot nuevo y envíale cualquier mensaje.
3. Abre `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` en el navegador y copia el número que
   aparece en `"chat":{"id": ...}` → `TELEGRAM_CHAT_ID`.

---

## 2) Ponerlo en marcha

### Opción 1 — En tu ordenador, una Raspberry Pi o un NAS (recomendada)
Con esta opción se pueden leer más fichas de tiendas y revisa cada 5 minutos.

```bash
cd ps5-bot
cp .env.example .env          # y rellena TELEGRAM_* y/o NTFY_TOPIC
pip install -r requirements.txt

python -m ps5_bot --test-notify   # te debe llegar "✅ Bot de consolas funcionando"
python -m ps5_bot --check         # qué fuentes responden y qué ha leído de cada una
python -m ps5_bot --loop          # se queda funcionando
```

Con Docker (se reinicia solo):

```bash
cp .env.example .env   # rellénalo
docker compose up -d --build
docker compose logs -f
```

### Opción 2 — GitHub Actions (gratis, sin tener nada encendido)
1. Crea un repositorio en GitHub y sube esta carpeta.
   - **Público**: los minutos son ilimitados. Tus claves no se ven, porque van en *Secrets*.
   - **Privado**: tienes 2.000 minutos gratis al mes. Cambia el `cron` del workflow a `3-59/30 * * * *`.
2. Ve a *Settings → Secrets and variables → Actions → New repository secret* y añade
   `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`, y/o `NTFY_TOPIC`.
3. En la pestaña *Actions*, abre «Bot PS5» y pulsa **Run workflow** para probarlo.
   A partir de ahí se ejecuta solo cada 10 minutos.
4. Para comprobar que los avisos llegan, vuelve a pulsar **Run workflow**, marca
   **«Solo enviar una notificación de prueba»** y lánzalo. Si falta alguna clave, la ejecución sale
   en rojo y el registro dice cuál falta.

Desde GitHub Actions, la fuente que funciona de forma fiable es **Chollometro**. Las tiendas suelen
bloquear a los servidores de GitHub. Además, GitHub desactiva las tareas programadas de los
repositorios públicos que pasan 60 días sin cambios. Te avisa por email y se reactivan con un clic.

---

## Personalizar (`config.yaml`)

- **`pvp`**: los precios oficiales. Actualízalos si Sony los cambia.
- **`modelos`**: deja solo los que te interesen, por ejemplo `[pro, xbox_x]`. Los posibles son
  `estandar`, `digital`, `pro` (PS5), `xbox_x`, `xbox_x_digital` (Series X), `xbox_s` y
  `xbox_s_1tb` (Series S).
- **`margen_euros`**: pon `10` si aceptas pagar hasta 10 € por encima del PVP.
- **`vendedor_no_confirmado`**: `avisar` o `ignorar`.
- **`reacondicionados`**: `activo: false` para no recibirlas; `precio_max_ratio: 0.8` para que solo
  te avise si la reacondicionada es al menos un 20 % más barata que la nueva.
- **`web.productos`**: añade o quita fichas. Pega la URL de la ficha y, si quieres, el modelo:
  ```yaml
  - { url: "https://www.elcorteingles.es/videojuegos/A12345678-.../", modelo: pro }
  ```
  Si `--check` dice que una ficha **ya no existe**, busca la nueva en la tienda y sustitúyela.
  Las tiendas cambian las fichas cuando sale una revisión de la consola (Chasis E, etc.).
- **`tiendas`**: puedes añadir otras tiendas españolas con su dominio, el nombre con el que aparecen
  como vendedor y su nombre en Chollometro.

## Comandos

| Comando | Qué hace |
|---|---|
| `python -m ps5_bot` | Hace una revisión y termina (es lo que usa GitHub Actions) |
| `python -m ps5_bot --loop` | Revisa sin parar |
| `python -m ps5_bot --check` | Diagnóstico de las fuentes. No envía avisos ni guarda nada |
| `python -m ps5_bot --dry-run` | Muestra los avisos en pantalla sin enviarlos |
| `python -m ps5_bot --test-notify` | Envía una notificación de prueba |
| `python -m pytest` | Ejecuta los tests (necesita `pip install -r requirements-dev.txt`) |

## Limitaciones

- La detección del vendedor lee el texto de las fichas y de los chollos, así que no es infalible.
  Revisa siempre quién vende antes de pagar.
- Si una tienda cambia el diseño de su web, puede que deje de leerse bien su ficha. `--check` te
  ayuda a detectarlo.
- PlayStation Direct (la tienda de Sony) no vende en España, así que no está incluida.
