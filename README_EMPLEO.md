# 💼 Bot de Telegram: trabajos de fin de semana cerca de Alcalá de Henares

Revisa portales de empleo varias veces al día y te manda un mensaje por **Telegram** cuando
sale una oferta que cumple estas condiciones:

- es para trabajar **solo sábados y domingos** (o lo parece; ver 🟢/🟡 más abajo),
- está **cerca de Alcalá de Henares**: Corredor del Henares, Meco, Torrejón, Azuqueca, Guadalajara, aeropuerto…,
- no pide títulos ni carnés que no tienes, ni es un puesto de jefe o encargado.

Además, ordena las ofertas según tu perfil y te dice en cada aviso por qué te encaja:
**almacén/logística** (tu mes en el almacén de Inditex), **alimentación** (tu carrera de Ciencia y
Tecnología de los Alimentos), **inglés**, **tienda/moda**, **ofertas para estudiantes**, hostelería,
promociones…

Ejemplo de aviso:

```
🟢 Solo fin de semana

Operario/a de Producción I+D - Fin de Semana y Festivos
🏢 Crit Interim España ETT
📍 Azuqueca de Henares (a unos 14 km)
📄 Indefinido · Jornada Intensiva · Sin experiencia previa
🗓 Publicada el 03/12/2026 · Trabajos.com

🕒 «Operario/a de Producción I+D - Fin de Semana y Festivos»

⭐ Encaja contigo
• Almacén / logística (tienes experiencia en el almacén de Inditex)
• Alimentación (relacionado con tu carrera de Ciencia y Tecnología de los Alimentos)
• Pensado para estudiantes

👉 Ver la oferta
```

- 🟢 **Solo fin de semana**: la oferta lo dice claramente («contrato de fin de semana», «sábados y
  domingos», «solo fines de semana», «fines de semana, 16 h», fechas que caen en sábado y domingo…).
- 🟡 **Revisa el horario**: habla de fines de semana pero no está claro que sea **solo** eso; por ejemplo,
  pone «disponibilidad fines de semana», incluye el viernes o dice «jornada completa». El aviso te
  explica qué tienes que mirar («⚠️ Ojo: …»).
- Se descartan las que piden trabajar entre semana: «de lunes a viernes», «domingo a jueves», «L-V»,
  40 horas, turnos rotativos, disponibilidad total…

---

## De dónde saca las ofertas

| Fuente | ¿Qué necesita? | Qué aporta |
|---|---|---|
| **Trabajos.com** | Nada | Ofertas de «fin de semana» de Madrid y Guadalajara |
| **Randstad** | Nada | Ofertas a tiempo parcial de esta ETT: mucho almacén, promociones y tiendas |
| **Adzuna** | Clave gratuita | Buscador que reúne ofertas de muchas webs |
| **InfoJobs** | Clave gratuita | El portal de empleo más grande de España (solo por su API oficial) |
| **Jooble** | Clave gratuita | Otro buscador que reúne ofertas de muchas webs |

Sin claves ya funciona con Trabajos.com y Randstad. Con las claves de Adzuna, InfoJobs y Jooble
(gratis, ver más abajo) recibirás bastantes más ofertas.

El bot **respeta las normas de cada web** (robots.txt) y espera unos segundos entre peticiones.
No intenta saltarse los bloqueos anti-robots: Indeed, LinkedIn y la web de InfoJobs bloquean a los
robots, así que esas no las lee (InfoJobs sí, a través de su API oficial).

---

## 1) Crea el bot de Telegram (5 minutos)

1. En Telegram, abre **@BotFather**, envía `/newbot`, ponle un nombre (p. ej. «Curro finde») y copia el
   **token** que te da: es tu `EMPLEO_TELEGRAM_TOKEN`.
2. Abre el chat de tu bot nuevo y pulsa **Iniciar** (o escríbele `/start`).
3. Consigue el **id de tu chat** (`EMPLEO_TELEGRAM_CHAT_ID`) de una de estas dos formas:
   - con el bot en tu ordenador: `python -m empleo_bot --chat-id`,
   - o abriendo en el navegador `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` y copiando el
     número de `"chat":{"id": ...}`.

> El bot solo hace caso a tu chat: si otra persona le escribe, la ignora.

## 2) Ponlo en marcha

### Opción A: GitHub Actions (gratis y sin dejar nada encendido) ✅ recomendada

1. En GitHub, en este repositorio, ve a *Settings → Secrets and variables → Actions →
   New repository secret* y crea `EMPLEO_TELEGRAM_TOKEN` y `EMPLEO_TELEGRAM_CHAT_ID`.
2. Pestaña **Actions** → «Bot empleo fin de semana» → **Run workflow**, marca
   **«Solo enviar un mensaje de prueba»** y lánzalo. Te tiene que llegar «✅ Bot de empleo funcionando».
3. Ya está: revisa las ofertas **cada hora, de 7:00 a 23:00**. Puedes forzar una búsqueda con
   **Run workflow** (sin marcar la casilla).

Con esta opción los comandos de Telegram (`/buscar`, `/pausa`…) se atienden en la siguiente
revisión, así que la respuesta puede tardar hasta una hora. GitHub desactiva las tareas programadas
de un repositorio público si pasa **60 días sin cambios**: te avisa por email y se reactivan con un clic.

### Opción B: en tu ordenador o una Raspberry Pi (responde al momento)

```bash
cd ps5-bot
cp .env.example .env              # rellena EMPLEO_TELEGRAM_TOKEN y EMPLEO_TELEGRAM_CHAT_ID
pip install -r requirements.txt

python -m empleo_bot --test-notify   # te debe llegar el mensaje de prueba
python -m empleo_bot --check         # qué webs responden y qué haría con cada oferta
python -m empleo_bot --loop          # se queda funcionando (revisa cada hora y responde al instante)
```

Con Docker (se reinicia solo): `docker compose up -d --build empleo-bot`.

> Usa **una sola** de las dos opciones: si funcionan a la vez, os repartiréis los comandos de Telegram.

## 3) Más ofertas con claves gratuitas (opcional)

Añádelas como *secrets* en GitHub (o en tu `.env`). Si falta una, el bot simplemente no usa esa fuente.

- **Adzuna** → regístrate en [developer.adzuna.com](https://developer.adzuna.com/signup) y copia el
  *Application ID* y la *Application Key* → `ADZUNA_APP_ID` y `ADZUNA_APP_KEY`.
- **InfoJobs** → entra en [developer.infojobs.net](https://developer.infojobs.net/) con tu cuenta de InfoJobs,
  registra una aplicación y copia el *Client ID* y el *Client Secret* → `INFOJOBS_CLIENT_ID` e
  `INFOJOBS_CLIENT_SECRET`.
- **Jooble** → pide la clave en [jooble.org/api/about](https://jooble.org/api/about) (te llega por email)
  → `JOOBLE_API_KEY`.

Comprueba con `python -m empleo_bot --check` (o en el registro de Actions) que pone ✅ en cada fuente.

---

## Comandos de Telegram

| Comando | Qué hace |
|---|---|
| `/buscar` | Busca ahora mismo |
| `/ultimas` | Las últimas ofertas que te ha enviado |
| `/criterios` | Qué busca, en qué zona y en qué webs |
| `/pausa` | Deja de avisarte (exámenes, ya has encontrado trabajo…) |
| `/reanudar` | Vuelve a avisarte |
| `/ayuda` | Lista de comandos |

## Cambiar lo que busca (`empleo.yaml`)

- **`ubicacion.distancia_max_km`**: 25 por defecto. Pon **35** para incluir Madrid capital (el bot ya
  tiene las distancias aproximadas de cada municipio en `ubicacion.municipios`; añade los que quieras).
- **`horario.avisar_probables`**: `false` para recibir solo las 🟢.
- **`horario.aceptar_viernes`**: `false` para descartar las de viernes a domingo.
- **`excluir`**: palabras que, si aparecen en el título, descartan la oferta. Por ejemplo, quita
  `carretiller*` si tienes el carné de carretillero o `conductor*` si quieres trabajos con coche.
- **`perfil`**: grupos de palabras que suben una oferta en el orden y salen en «⭐ Encaja contigo».
- **`avisos.max_por_ejecucion`**: máximo de mensajes por revisión (8); el resto llega en la siguiente.
- **`consultas`**: lo que se busca en Adzuna, InfoJobs y Jooble.

## Comandos de terminal

| Comando | Qué hace |
|---|---|
| `python -m empleo_bot` | Una revisión y termina (lo que usa GitHub Actions) |
| `python -m empleo_bot --loop` | Funciona sin parar y responde al momento a los comandos |
| `python -m empleo_bot --check` | Diagnóstico de fuentes y filtros. No envía nada ni guarda nada |
| `python -m empleo_bot --dry-run` | Muestra en pantalla los avisos que enviaría, sin enviarlos |
| `python -m empleo_bot --test-notify` | Envía un mensaje de prueba |
| `python -m empleo_bot --chat-id` | Muestra el id de tu chat con el bot |
| `python -m pytest` | Ejecuta los tests (`pip install -r requirements-dev.txt`) |

## Limitaciones y consejos

- El bot lee el texto de las ofertas. Muchas no dicen el horario con claridad, por eso existen las 🟡.
  **Lee siempre la oferta antes de inscribirte.**
- La primera vez te puede mandar varias ofertas de golpe (las de las últimas 3 semanas, como mucho 8
  por revisión). Después, solo las nuevas.
- Si una web cambia su diseño, puede dejar de leerse bien: `--check` te lo dice.
- Ideas para buscar también por tu cuenta: crea alertas de email con «fin de semana» + «Alcalá de
  Henares» en Indeed, LinkedIn e InfoJobs, y mira las webs de empleo de las cadenas con tiendas en
  los centros comerciales de la zona (Quadernillos, La Dehesa, Alcalá Magna, Parque Corredor):
  Inditex, Mercadona, Carrefour, Alcampo, Primark, Decathlon, cadenas de comida rápida…
