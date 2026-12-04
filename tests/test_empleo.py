import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from empleo_bot import main as bot
from empleo_bot.config import load_config
from empleo_bot.matching import FINDE, NO, PROBABLE, classify_schedule, evaluate
from empleo_bot.models import Job
from empleo_bot.sources import Context, adzuna, infojobs, jooble, randstad, trabajos
from empleo_bot.state import State
from empleo_bot.telegram import Telegram, format_job, handle_updates

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures" / "empleo"
TODAY = date(2026, 12, 4)       # viernes


@pytest.fixture()
def cfg():
    return load_config(ROOT / "empleo.yaml")


def sched(cfg, title, desc="", tags=()):
    return classify_schedule(title, desc, list(tags), cfg, TODAY)


# --- horario --------------------------------------------------------------------

@pytest.mark.parametrize("title,desc,tags,level", [
    ("Reponedor/a de Supermercado (Fines de Semana.  16h)", "", ["A tiempo parcial"], FINDE),
    ("Dependienta", "Contrato de fin de semana, 16 horas semanales.", [], FINDE),
    ("Camarero/a", "Horario: sábados y domingos de 10 a 18h.", [], FINDE),
    ("Operario/a de producción", "Jornada intensiva de fines de semana y festivos en turnos de 12 horas (6:00 a 18:00)",
     [], FINDE),
    ("Weekend staff - English speaking", "", [], FINDE),
    ("Ayudante de cocina", "Turnos S y D de 10 a 22h", [], FINDE),
    ("Promotor/a del 12/12/2026 al 13/12/2026", "", [], FINDE),                  # sábado y domingo
    ("Azafata", "Solo fines de semana, ideal estudiantes", [], FINDE),
    ("Camarero/a", "Disponibilidad para trabajar los fines de semana y festivos", ["Media Jornada"], PROBABLE),
    ("Mozo/a de almacén para fines de semana", "", ["Jornada Completa"], PROBABLE),
    ("Monitor/a de ocio", "Trabajo de viernes a domingo por las tardes", [], PROBABLE),
    ("Dependiente/a", "Disponibilidad sábados y domingos", [], PROBABLE),
    ("Mozo/a de almacén", "Turno de lunes a viernes de 8 a 16h. Disponibilidad fines de semana.", [], NO),
    ("Carretillero/a Frontal en Loeches (Turno: Domingo a Jueves de 18:00h a 00:00h)", "", [], NO),
    ("Promotor/a de alimentación Torrejón de Ardoz Del 04/12/2026 al 07/12/2026", "", [], NO),   # vie-lun
    ("Cajero/a reponedor/a 40h", "Disponibilidad fines de semana", [], NO),
    ("Auxiliar administrativo/a", "Horario L-V de 9 a 14h y algún sábado", [], NO),
    ("Dependiente/a", "Jornada completa de lunes a sábado", [], NO),
    ("Mozo almacén turno mañana (20h)", "Incorporación inmediata", [], NO),
    ("Mozo del 10 al 23 de diciembre", "Disponibilidad fines de semana", [], NO),
])
def test_schedule(cfg, title, desc, tags, level):
    assert sched(cfg, title, desc, tags).level == level


def test_schedule_warnings_and_options(cfg):
    s = sched(cfg, "Mozo/a de almacén para fines de semana", "", ["Jornada Completa"])
    assert "jornada completa" in " ".join(s.warnings)
    s = sched(cfg, "Monitor/a", "Trabajo de viernes a domingo")
    assert "viernes" in " ".join(s.warnings)
    no = sched(cfg, "Carretillero/a (Turno: Domingo a Jueves)")
    assert no.level == NO and "domingo a jueves" in no.reason.lower()

    cfg.accept_friday = False
    assert sched(cfg, "Monitor/a", "Trabajo de viernes a domingo").level == NO
    cfg.accept_probable = False
    assert sched(cfg, "Camarero/a", "Disponibilidad fines de semana").level == NO
    assert sched(cfg, "Camarero/a fines de semana", "").level == FINDE


def test_schedule_real_randstad_campaign(cfg):
    d = randstad.parse_detail((FIX / "randstad_detalle_promotor.html").read_text(encoding="utf-8"))
    s = sched(cfg, "Promotor o promotora de bebidas alcohólicas Alcalá de Henares Campaña navidad", d["description"])
    assert s.level == PROBABLE
    w = " ".join(s.warnings)
    assert "viernes" in w and "lunes" in w and "martes" in w


# --- zona y exclusiones -------------------------------------------------------------

def job(title="Dependiente/a fines de semana", location="Alcalá de Henares, Madrid", desc="", tags=(), **kw):
    return Job(source=kw.pop("source", "trabajos"), source_id=kw.pop("source_id", title), title=title,
               url=kw.pop("url", "https://example.org/" + str(abs(hash(title)))), location=location,
               description=desc, tags=list(tags), **kw)


@pytest.mark.parametrize("title,location,place,km", [
    ("Mozo/a", "Torrejón De Ardoz , Madrid", "Torrejón de Ardoz", 11),
    ("Cajero/a", "Coslada, Madrid", "Coslada", 22),
    ("Operario/a", "Azuqueca de Henares, Guadalajara", "Azuqueca de Henares", 14),
    ("Operario/a", "Guadalajara, Guadalajara", "Guadalajara", 25),
    ("Únete a nuestro equipo. Aeropuerto Barajas T4", "Madrid, Madrid", "Aeropuerto Madrid-Barajas", 22),
    ("Promotor/a Alcalá de Henares", "Madrid", "Alcalá de Henares", 0),
    ("Teleoperador/a", "Teletrabajo", "Teletrabajo", None),
])
def test_zone_ok(cfg, title, location, place, km):
    ev = evaluate(job(title, location), cfg, TODAY, quick=True)
    assert ev.ok, ev.reasons
    assert ev.place.name == place and ev.place.km == km


def test_zone_rejections_and_generic(cfg):
    assert evaluate(job("Mozo/a", "Getafe, Madrid"), cfg, TODAY, quick=True).reasons == \
        ["fuera de la zona (Getafe, Madrid)"]
    madrid = job("Mozo/a", "Madrid, Madrid")
    assert "32 km" in evaluate(madrid, cfg, TODAY, quick=True).reasons[0]
    generic = evaluate(job("Reponedor/a", "Todo Madrid Madrid"), cfg, TODAY, quick=True)
    assert generic.ok and generic.place.kind == "generica"
    cfg.max_km = 35
    assert evaluate(madrid, cfg, TODAY, quick=True).ok
    cfg.accept_generic = False
    assert not evaluate(job("Reponedor/a", "Todo Madrid Madrid"), cfg, TODAY, quick=True).ok


@pytest.mark.parametrize("title,tags,excluded", [
    ("Vigilantes/as de seguridad Alcampo-Villalbilla", [], True),
    ("Conductor/a con carnet VTC - Jornada parcial", [], True),
    ("Personal carrista FIN DE SEMANA Hipermercado (H/M/D)", ["Discapacidad", "Media Jornada"], True),
    ("Encargado/a de tienda fines de semana", [], True),
    ("Enfermera/o fines de semana", [], True),
    ("Dependiente/a fines de semana", [], False),
    ("Mozo/a de almacén fines de semana", [], False),
])
def test_exclusions(cfg, title, tags, excluded):
    ev = evaluate(job(title, tags=tags), cfg, TODAY, quick=True)
    assert (not ev.ok) == excluded, ev.reasons


def test_old_offers_are_ignored(cfg):
    assert not evaluate(job(published=date(2026, 10, 1)), cfg, TODAY, quick=True).ok
    assert evaluate(job(published=date(2026, 12, 1)), cfg, TODAY, quick=True).ok


def test_profile(cfg):
    ev = evaluate(job("Mozo/a de almacén fines de semana", "Meco, Madrid", "Picking y preparación de pedidos"),
                  cfg, TODAY)
    assert ev.ok and ev.schedule.level == FINDE and ev.place.name == "Meco"
    assert any("Almacén" in p for p in ev.profile)
    ev2 = evaluate(job("Promotor/a de alimentación fines de semana", desc="Degustaciones en supermercados. Inglés"),
                   cfg, TODAY)
    labels = " ".join(ev2.profile)
    assert "Alimentación" in labels and "Promociones" in labels and "inglés" in labels
    assert ev2.score > evaluate(job("Recepcionista fines de semana"), cfg, TODAY).score


# --- fuentes ----------------------------------------------------------------------

def test_trabajos_list_and_detail():
    jobs = {j.source_id: j for j in trabajos.parse_list((FIX / "trabajos_lista.html").read_text(encoding="utf-8"))}
    assert len(jobs) == 6
    mozo = jobs["1196594435"]
    assert mozo.title == "MOZO/A DE ALMACEN PARA FINES DE SEMANA"
    assert mozo.company == "Temps" and mozo.location == "Torrejón De Ardoz, Madrid"
    assert mozo.published == date(2026, 11, 13) and mozo.salary == "17.000 € - 18.000 €"
    assert mozo.tags == ["De duracion determinada", "Jornada Completa"]
    assert mozo.url.startswith("https://www.trabajos.com/ofertas/1196594435/")

    desc, tags, salary = trabajos.parse_detail((FIX / "trabajos_detalle.html").read_text(encoding="utf-8"))
    assert "fines de semana y festivos" in desc and "Nunca env" not in desc
    assert tags == ["Indefinido", "Media Jornada", "Experiencia: Sin Experiencia"] and salary is None


def test_trabajos_real_cards_evaluation(cfg):
    jobs = trabajos.parse_list((FIX / "trabajos_lista.html").read_text(encoding="utf-8"))
    res = {j.source_id: evaluate(j, cfg, TODAY) for j in jobs}
    assert not res["1196604474"].ok                     # vigilantes: excluida
    assert res["1196594435"].ok and res["1196594435"].schedule.level == PROBABLE   # dice jornada completa
    assert res["1196604433"].ok and res["1196604433"].place.name == "Aeropuerto Madrid-Barajas"


def test_randstad_list_and_detail():
    url = "https://www.randstad.es/candidatos/ofertas-empleo/p-madrid/jt-parcial/"
    jobs = {j.source_id: j for j in randstad.parse_list((FIX / "randstad_lista.html").read_text(encoding="utf-8"), url)}
    assert len(jobs) == 5
    p = jobs["3028672"]
    assert p.location == "Alcalá de Henares, Madrid" and p.salary == "9,35 €/hora"
    assert p.published == date(2026, 12, 2) and "/oferta/" in p.url
    assert jobs["3029294"].salary is None                # "no informado"

    d = randstad.parse_detail((FIX / "randstad_detalle.html").read_text(encoding="utf-8"))
    assert "picking" in d["description"] and d["company"] == "Randstad Inhouse Services"
    assert d["description"].count("Contratos QUINCENALES") == 1


def test_adzuna_parse():
    data = {"results": [
        {"id": "42", "title": "<strong>Dependiente</strong> fines de semana", "description": "Sábados y domingos…",
         "redirect_url": "https://www.adzuna.es/details/42", "created": "2026-12-02T09:00:00Z",
         "company": {"display_name": "Tienda SL"}, "location": {"display_name": "Torrejón de Ardoz, Madrid",
                                                                 "area": ["España", "Madrid", "Torrejón de Ardoz"]},
         "salary_min": 9000, "salary_max": 10000, "salary_is_predicted": "0", "contract_time": "part_time"},
        {"id": "43", "title": "Sin enlace"},
    ]}
    (j,) = adzuna.parse_results(data)
    assert (j.key, j.title, j.company, j.location) == ("adzuna:42", "Dependiente fines de semana", "Tienda SL",
                                                       "Torrejón de Ardoz, Madrid")
    assert j.salary == "9.000 € - 10.000 €" and j.tags == ["Jornada parcial"] and j.published == date(2026, 12, 2)


def test_infojobs_parse():
    data = {"offers": [{"id": "abc123", "title": "Mozo almacén fin de semana", "city": "Meco",
                        "province": {"id": 33, "value": "Madrid"}, "link": "https://www.infojobs.net/meco/x/of-iabc123",
                        "author": {"name": "Logística SA"}, "published": "2026-12-03T10:00:00.000Z",
                        "salaryDescription": "10€ - 11€ Bruto/hora", "workDay": {"value": "Parcial - Indiferente"},
                        "contractType": {"value": "De duración determinada"}, "experienceMin": {"value": "No Requerida"},
                        "requirementMin": "Disponibilidad sábados y domingos"}]}
    (j,) = infojobs.parse_offers(data)
    assert j.location == "Meco, Madrid" and j.company == "Logística SA" and j.published == date(2026, 12, 3)
    assert j.tags == ["De duración determinada", "Jornada parcial - indiferente", "Experiencia: No Requerida"]
    assert infojobs.parse_detail({"description": "<p>Turno de <b>fin de semana</b></p>", "minRequirements": "ESO"}) \
        == "Turno de fin de semana\nESO"


def test_jooble_parse():
    data = {"jobs": [{"title": "Camarero/a fines de semana", "location": "Alcalá de Henares",
                      "snippet": "&nbsp;<b>Fines de semana</b> en terraza", "salary": "", "type": "Media jornada",
                      "link": "https://jooble.org/desc/1", "company": "Bar Pepe", "updated": "2026-12-01T00:00:00.0000000",
                      "id": 99}]}
    (j,) = jooble.parse_jobs(data)
    assert j.key == "jooble:99" and j.description == "Fines de semana en terraza" and j.salary is None
    assert j.tags == ["Media jornada"] and j.published == date(2026, 12, 1)


def test_sources_skip_without_keys(cfg):
    ctx = Context(cfg=cfg, fetcher=None, http=None, report=[], env={})
    assert adzuna.search(ctx) == [] and infojobs.search(ctx) == [] and jooble.search(ctx) == []
    assert [r[2] for r in ctx.report] == ["sin_claves"] * 3


def test_redact_keys(cfg):
    ctx = Context(cfg=cfg, fetcher=None, http=None, report=[], env={"JOOBLE_API_KEY": "secreto-123456"})
    ctx.note("jooble", "https://jooble.org/api/secreto-123456", "error", "url: /api/secreto-123456 caído")
    assert "secreto" not in json.dumps(ctx.report)


# --- ciclo completo --------------------------------------------------------------------

class FakeTelegram:
    def __init__(self, chat_id="42"):
        self.chat_id, self.sent = chat_id, []

    def send(self, text, chat_id=None, silent=False):
        self.sent.append((chat_id or self.chat_id, text))
        return True


def fake_source(jobs, details=None):
    calls = []

    def search(ctx):
        return [Job(**j.__dict__) for j in jobs]

    def load_detail(j, ctx):
        calls.append(j.source_id)
        if details and j.source_id in details:
            j.description, j.has_detail = details[j.source_id], True
        return True

    return SimpleNamespace(search=search, load_detail=load_detail, calls=calls)


def test_run_cycle(cfg, tmp_path, monkeypatch):
    a = fake_source([
        job("Mozo/a de almacén", "Torrejón de Ardoz, Madrid", source_id="1", source="trabajos"),
        job("Camarero/a fines de semana", "Getafe, Madrid", source_id="2", source="trabajos"),       # fuera de zona
        job("Dependiente/a", "Meco, Madrid", "Jornada completa de lunes a viernes", source_id="3", source="trabajos"),
    ], details={"1": "Contrato de fin de semana: sábados y domingos, 16 horas semanales."})
    b = fake_source([job("MOZO/A DE ALMACÉN", "Torrejón de Ardoz, Madrid", "Fines de semana",
                         source_id="x", source="randstad")])                                      # repetida
    monkeypatch.setattr(bot, "SOURCES", {"trabajos": a, "randstad": b})
    cfg.sources = {"trabajos": {}, "randstad": {}}
    state, tg = State(tmp_path / "s.json"), FakeTelegram()
    ctx = Context(cfg=cfg, fetcher=None, http=None, env={})

    res = bot.run_cycle(cfg, state, ctx, tg, today=TODAY)
    assert res.sent == 1 and len(tg.sent) == 1
    assert "Mozo/a de almacén" in tg.sent[0][1] and "🟢" in tg.sent[0][1]
    assert sorted(a.calls) == ["1", "3"]            # solo se leen las fichas de las ofertas de la zona
    assert state.seen["trabajos:2"]["ok"] is False and state.seen["randstad:x"]["why"] == "repetida en otra web"
    state.save()

    state2, tg2 = State(tmp_path / "s.json"), FakeTelegram()
    assert bot.run_cycle(cfg, state2, ctx, tg2, today=TODAY).sent == 0 and tg2.sent == []
    assert state2.sent[-1]["title"] == "Mozo/a de almacén"


def test_run_cycle_retries_when_detail_fails(cfg, tmp_path, monkeypatch):
    src = fake_source([job("Dependiente/a", "Meco, Madrid", source_id="1")])
    src.load_detail = lambda j, ctx: False                      # la ficha no se ha podido leer
    monkeypatch.setattr(bot, "SOURCES", {"trabajos": src})
    cfg.sources = {"trabajos": {}}
    state = State(tmp_path / "s.json")
    ctx = Context(cfg=cfg, fetcher=None, http=None, env={})
    assert bot.run_cycle(cfg, state, ctx, FakeTelegram(), today=TODAY).sent == 0
    assert not state.is_seen("trabajos:1")                      # se reintentará


def test_run_cycle_limit_and_dry_run(cfg, tmp_path, monkeypatch):
    src = fake_source([job(f"Dependiente/a fines de semana {i}", "Meco, Madrid", "Solo fines de semana",
                           source_id=str(i)) for i in range(5)])
    monkeypatch.setattr(bot, "SOURCES", {"trabajos": src})
    cfg.sources, cfg.max_notifications = {"trabajos": {}}, 2
    state, tg = State(tmp_path / "s.json"), FakeTelegram()
    ctx = Context(cfg=cfg, fetcher=None, http=None, env={})
    assert bot.run_cycle(cfg, state, ctx, None, dry_run=True, today=TODAY).sent == 2
    assert state.seen == {}                             # --dry-run no recuerda nada
    res = bot.run_cycle(cfg, state, ctx, tg, today=TODAY)
    assert (res.sent, res.pending) == (2, 3)
    assert bot.run_cycle(cfg, state, ctx, tg, today=TODAY).sent == 2     # el resto llega después


# --- Telegram ---------------------------------------------------------------------------

def test_format_job(cfg):
    j = job("Mozo/a de almacén fines de semana <urgente>", "Torrejón De Ardoz, Madrid", "Contrato de fin de semana",
            company="ETT & Co", salary="10 €/hora", tags=["Media Jornada"], published=date(2026, 12, 3),
            url="https://example.org/o?a=1&b=2")
    text = format_job(j, evaluate(j, cfg, TODAY))
    assert text.startswith("🟢 <b>Solo fin de semana</b>")
    assert "&lt;urgente&gt;" in text and "ETT &amp; Co" in text and "a unos 11 km" in text
    assert 'href="https://example.org/o?a=1&amp;b=2"' in text and "Encaja contigo" in text
    assert "Publicada el 03/12/2026" in text


def test_commands(cfg, tmp_path):
    state, tg = State(tmp_path / "s.json"), FakeTelegram("42")

    def upd(i, text, chat=42):
        return {"update_id": i, "message": {"chat": {"id": chat}, "text": text}}

    asked = handle_updates(tg, state, cfg, [upd(1, "/pausa"), upd(2, "/buscar@MiBot"), upd(3, "/pausa", chat=666)], [])
    assert state.paused and not asked and state.tg_offset == 4
    assert len(tg.sent) == 2 and all(c == "42" for c, _ in tg.sent)       # el chat 666 se ignora
    assert handle_updates(tg, state, cfg, [upd(4, "/reanudar")], []) and not state.paused
    handle_updates(tg, state, cfg, [upd(5, "/criterios"), upd(6, "/ultimas"), upd(7, "/start")], ["Trabajos.com ✅"])
    texts = [t for _, t in tg.sent[-3:]]
    assert "Lo que busco" in texts[0] and "25 km" in texts[0]
    assert "Todavía no" in texts[1] and "/buscar" in texts[2]


class _Recorder(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Recorder.calls.append((self.path, body))
        result = [{"update_id": 7, "message": {"chat": {"id": 42}, "text": "/start"}}] if "getUpdates" in self.path else {}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True, "result": result}).encode())

    def log_message(self, *a):
        pass


def test_telegram_http(monkeypatch):
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    srv = HTTPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        tg = Telegram("TOKEN", "42", api_base=f"http://127.0.0.1:{srv.server_address[1]}")
        assert tg.send("<b>hola</b>")
        assert tg.updates(5, 0)[0]["update_id"] == 7
    finally:
        srv.shutdown()
    (p1, send), (p2, upd) = _Recorder.calls[-2:]
    assert p1 == "/botTOKEN/sendMessage" and send["chat_id"] == "42" and send["parse_mode"] == "HTML"
    assert send["link_preview_options"] == {"is_disabled": True}
    assert p2 == "/botTOKEN/getUpdates" and upd["offset"] == 5
