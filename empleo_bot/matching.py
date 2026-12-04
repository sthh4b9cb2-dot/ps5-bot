"""Reglas que deciden si una oferta merece aviso.

1. Horario: que sea de fin de semana (🟢 seguro / 🟡 probable) y no pida entre semana.
2. Zona: que esté en un municipio cercano (empleo.yaml → ubicacion.municipios).
3. Exclusiones: títulos que piden carnés, títulos o puestos de responsabilidad.
4. Perfil: no descarta; ordena las ofertas y explica por qué te encajan.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .config import Config, Town
from .models import Job
from .text import fold, simple, snippet, squash

FINDE = "finde"          # 🟢 está claro que es solo fin de semana
PROBABLE = "probable"    # 🟡 habla de fines de semana, pero hay que revisar el horario
NO = "no"


@dataclass
class Place:
    name: str
    km: float | None
    kind: str                  # "municipio" | "generica" | "remoto"
    note: str | None = None    # p. ej. "según el título"


@dataclass
class Schedule:
    level: str
    evidence: str | None = None
    warnings: list[str] = field(default_factory=list)
    reason: str | None = None  # por qué se descarta (level == NO)


@dataclass
class Evaluation:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    place: Place | None = None
    schedule: Schedule | None = None
    profile: list[str] = field(default_factory=list)
    score: float = 0.0


# ─── Horario ─────────────────────────────────────────────────────────────────

DAYS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
SAT, SUN, FRI = 5, 6, 4
_DAY = r"(lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)"
_WE = r"(?:fin(?:es)? de semana|findes?|week ?-?ends?|sabados?|domingos?)"

_DAY_RANGE = re.compile(rf"\b(?:(?:de|del|desde)\s+(?:el\s+)?)?{_DAY}\s+(?:a|al|hasta(?:\s+el)?)\s+{_DAY}\b")
_ABBR_WEEKDAYS = re.compile(r"\b(?:de\s+)?L\s*(?:-|a|al)\s*[VSD]\b")         # "L-V", "L a D" (en el original)
_ABBR_WEEKEND = re.compile(r"\b(?:S\s*(?:y|-)\s*D|SyD)\b")                   # "S y D", "S-D"

_MONTHS = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
           "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
_MONTH = r"(" + "|".join(_MONTHS) + r")"
_DATE_RANGE_NUM = re.compile(
    r"\b(?:del|desde el|de)?\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\s*(?:al|a|-|hasta(?: el)?)\s*(?:el\s+)?"
    r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_DATE_RANGE_TXT = re.compile(
    rf"\b(?:del|desde el)\s+(\d{{1,2}})(?:\s+de\s+{_MONTH})?\s+(?:al|hasta el)\s+(\d{{1,2}})\s+de\s+{_MONTH}\b")

_STRONG_PATTERNS = [
    re.compile(rf"\b(?:solo|solamente|unicamente|exclusivamente|only|just)\s+(?:(?:los|las|el|on)\s+)?{_WE}"),
    re.compile(rf"\b(?:contratos?|trabajos?|empleos?|puestos?|turnos?|jornadas?|horarios?|personal|refuerzos?|equipo"
               rf"|plantilla|servicios?|vacantes?|ofertas?|posicion(?:es)?|campanas?|shifts?|jobs?)"
               rf"(?:\s+[a-z]+)?\s+(?:(?:de|para|en|durante|los|el|on)\s+)+{_WE}"),   # "turno fijo de fines de semana"
    re.compile(r"\bweekends?\s+(?:only|shifts?|jobs?|work|staff|team)\b"),
]
_SAT_AND_SUN = re.compile(r"\bsabados?\s*(?:,|y|e|/|-|&)\s*domingos?\b")
_AVAILABILITY_BEFORE = re.compile(r"disponibilidad(?: para trabajar| horaria)?(?: los| las| en)?\s*$")
_WEEKEND_TERM = re.compile(rf"\b{_WE}\b")
_WEEKDAY_NAME = re.compile(r"\b(lunes|martes|miercoles|jueves)\b")
_FRIDAY = re.compile(r"\bviernes\b")

_HARD = [
    (re.compile(r"\b(?:jornada completa|tiempo completo|full ?-?time)\b"), "jornada completa"),
    (re.compile(r"\bdisponibilidad (?:horaria )?(?:total|completa|absoluta|plena)\b"), "piden disponibilidad total"),
    (re.compile(r"\bturnos? rotativos?\b"), "turnos rotativos"),
    (re.compile(r"\bentre semana\b"), "también entre semana"),
    (re.compile(r"\b(?:5|6|cinco|seis) dias (?:a la semana|semanales|por semana|de 7)\b"), "5 o 6 días a la semana"),
]
_HOURS_WEEKLY = re.compile(r"\b(\d{1,2})(?:[.,]5)?\s*(?:h|hrs?|horas)\.?\s*(?:semanales|/\s*semana|a la semana"
                           r"|por semana|semana|sem)\b")
_HOURS_CONTRACT = re.compile(r"\b(?:contrato|jornada)\s+(?:parcial\s+)?(?:de\s+)?(\d{1,2})\s*(?:h|hrs?|horas)\b")
_HOURS_BARE = re.compile(r"(?<![\d:.,\-/])(?<! a )(?<!de )(?<!las )(?<!sta )\b(\d{1,2})\s*(?:h|horas)\b(?!\s*[:.]?\d)")


def _day_index(word: str) -> int:
    w = word if word in DAYS else word[:-1]
    return DAYS.index(w)


def _days_between(a: int, b: int) -> set[int]:
    out, i = {a}, a
    while i != b:
        i = (i + 1) % 7
        out.add(i)
    return out


def _infer_year(day: int, month: int, year: str | None, today: date) -> date | None:
    try:
        if year:
            y = int(year)
            return date(y + 2000 if y < 100 else y, month, day)
        d = date(today.year, month, day)
        if d < today - timedelta(days=90):
            d = date(today.year + 1, month, day)
        return d
    except ValueError:
        return None


def _date_ranges(folded: str, today: date) -> list[tuple[int, int, set[int]]]:
    """Rangos de fechas ("del 12/12 al 13/12", "del 10 al 23 de diciembre") -> días de la semana que cubren."""
    out = []
    for m in _DATE_RANGE_NUM.finditer(folded):
        d1 = _infer_year(int(m.group(1)), int(m.group(2)), m.group(3) or m.group(6), today)
        d2 = _infer_year(int(m.group(4)), int(m.group(5)), m.group(6), today)
        if d1 and d2:
            out.append((m.start(), m.end(), d1, d2))
    for m in _DATE_RANGE_TXT.finditer(folded):
        mon2 = _MONTHS[m.group(4)]
        mon1 = _MONTHS[m.group(2)] if m.group(2) else mon2
        d1 = _infer_year(int(m.group(1)), mon1, None, today)
        d2 = _infer_year(int(m.group(3)), mon2, None, today)
        if d1 and d2:
            out.append((m.start(), m.end(), d1, d2))
    result = []
    for s, e, d1, d2 in out:
        if d2 < d1 and d1.month == 12 and d2.month == 1:
            d2 = d2.replace(year=d1.year + 1)
        if not timedelta(0) <= d2 - d1 <= timedelta(days=62):
            continue
        days = {(d1 + timedelta(days=i)).weekday() for i in range((d2 - d1).days + 1)}
        result.append((s, e, days))
    return result


def _weekly_hours(title_f: str, body_f: str) -> list[tuple[int, str, int]]:
    """Horas semanales que se mencionan -> [(horas, campo, posición)]."""
    out = []
    for field_name, text in (("t", title_f), ("b", body_f)):
        for rx in (_HOURS_WEEKLY, _HOURS_CONTRACT):
            out += [(int(m.group(1)), field_name, m.start()) for m in rx.finditer(text)]
    out += [(int(m.group(1)), "t", m.start()) for m in _HOURS_BARE.finditer(title_f)]
    return [h for h in out if 2 <= h[0] <= 48]


def classify_schedule(title: str, description: str, tags: list[str], cfg: Config,
                      today: date | None = None) -> Schedule:
    today = today or date.today()
    title_o = squash(title)
    body_o = squash(" · ".join([description or ""] + list(tags or [])))
    fields = {"t": [title_o, fold(title_o)], "b": [body_o, fold(body_o)]}

    strong: list[tuple[str, int, int]] = []    # (campo, inicio, fin) de la prueba
    weak: list[tuple[str, int, int]] = []
    hard: list[str] = []
    soft: list[str] = []
    friday = False

    for key, (orig, f) in fields.items():
        # 1) rangos de días ("de lunes a viernes", "de viernes a domingo") y de fechas
        masked = list(f)
        ranges = [(m.start(), m.end(), _days_between(_day_index(m.group(1)), _day_index(m.group(2))))
                  for m in _DAY_RANGE.finditer(f)]
        ranges += _date_ranges(f, today)
        for s, e, days in ranges:
            masked[s:e] = " " * (e - s)
            if days <= {SAT, SUN}:
                strong.append((key, s, e))
            elif days <= {FRI, SAT, SUN}:
                friday = True
                weak.append((key, s, e))
            else:
                hard.append(f"horario «{orig[s:e]}»")
        for m in _ABBR_WEEKDAYS.finditer(orig):
            masked[m.start():m.end()] = " " * (m.end() - m.start())
            hard.append(f"horario «{m.group(0).strip()}»")
        for m in _ABBR_WEEKEND.finditer(orig):
            strong.append((key, m.start(), m.end()))
        fields[key].append("".join(masked))

    hours = _weekly_hours(fields["t"][1], fields["b"][1])
    if any(h >= 30 for h, _, _ in hours):
        hard.append(f"{max(h for h, _, _ in hours)} horas semanales")
    part_time_hours = [(k, pos) for h, k, pos in hours if h <= 20]

    for key, (orig, f, masked) in fields.items():
        if key == "t":
            m = _WEEKEND_TERM.search(masked)
            if m:
                strong.append((key, m.start(), m.end()))
        for rx in _STRONG_PATTERNS:
            strong += [(key, m.start(), m.end()) for m in rx.finditer(masked)]
        for m in _SAT_AND_SUN.finditer(masked):
            if _AVAILABILITY_BEFORE.search(masked[max(0, m.start() - 45):m.start()]):
                weak.append((key, m.start(), m.end()))
            else:
                strong.append((key, m.start(), m.end()))
        for m in _WEEKEND_TERM.finditer(masked):
            weak.append((key, m.start(), m.end()))
            # "fines de semana ... 16 h": pocas horas semanales junto a la mención
            if any(k == key and abs(pos - m.start()) <= 80 for k, pos in part_time_hours):
                strong.append((key, m.start(), m.end()))
        for rx, label in _HARD:
            m = rx.search(masked)
            if m:
                hard.append(label)
        names = [orig[m.start():m.end()].lower() for m in _WEEKDAY_NAME.finditer(masked)]
        if names:
            soft.append("también menciona " + ", ".join(dict.fromkeys(names)))
        if _FRIDAY.search(masked):
            friday = True

    def evidence(hits):
        key, s, e = sorted(hits, key=lambda h: (h[0] != "t", h[1]))[0]
        orig = fields[key][0]
        return orig if key == "t" else snippet(orig, s, e)

    hard = list(dict.fromkeys(hard))
    soft = list(dict.fromkeys(soft))
    if not strong and not weak:
        return Schedule(NO, reason=("no es de fin de semana: " + ", ".join(hard)) if hard
                        else "no menciona fines de semana")
    if hard and not strong:
        return Schedule(NO, evidence=evidence(weak), reason="no es solo de fin de semana: " + ", ".join(hard))

    warnings = []
    level = FINDE if strong else PROBABLE
    if hard:
        level = PROBABLE
        warnings.append("pero dice: " + ", ".join(hard))
    if friday:
        if not cfg.accept_friday:
            return Schedule(NO, evidence=evidence(strong or weak), reason="incluye viernes")
        level = PROBABLE
        warnings.append("puede incluir viernes")
    if soft:
        level = PROBABLE
        warnings.append("; ".join(soft))
    if not strong and not friday and not soft:
        warnings.append("no dice si es SOLO fin de semana")
    if level == PROBABLE and not cfg.accept_probable:
        return Schedule(NO, evidence=evidence(strong or weak), warnings=warnings,
                        reason="no está claro que sea solo fin de semana")
    return Schedule(level, evidence=evidence(strong or weak), warnings=warnings)


# ─── Zona ────────────────────────────────────────────────────────────────────

_GENERIC = re.compile(
    r"\b(?:todo madrid|toda la comunidad|comunidad de madrid|varias (?:localidades|ubicaciones|poblaciones|zonas"
    r"|tiendas|centros)|toda la provincia|provincia de (?:madrid|guadalajara)|madrid y alrededores|madrid provincia"
    r"|corredor del henares|zona este|toda espana|nacional|espana|spain)\b")
_REMOTE = re.compile(r"\b(?:teletrabajo|remoto|en remoto|desde casa|remote|home office|trabajo a distancia)\b")
_CAPITALS = {"madrid", "madrid capital", "madrid ciudad", "guadalajara", "guadalajara capital"}


def _find_town(text: str, towns: list[Town], skip_province_names: bool = True) -> Town | None:
    for t in towns:
        if skip_province_names and t.is_province_name:
            continue
        if t.regex.search(text):
            return t
    return None


def match_place(job: Job, cfg: Config) -> Place | None:
    loc = simple(job.location)
    title = simple(job.title)
    city = simple((job.location or "").split(",")[0])

    t = _find_town(loc, cfg.towns)
    if t:
        return Place(t.name, t.km, "municipio")
    if _REMOTE.search(loc) or _REMOTE.search(title):
        return Place("Teletrabajo", None, "remoto")
    t = _find_town(title, cfg.towns)
    if t:
        return Place(t.name, t.km, "municipio", "según el título")
    if city in _CAPITALS or loc in _CAPITALS:
        name = "madrid" if city.startswith("madrid") or loc.startswith("madrid") else "guadalajara"
        t = next((x for x in cfg.towns if simple(x.name) == name), None)
        if t:
            return Place(t.name, t.km, "municipio")
    if _GENERIC.search(loc):
        return Place(squash(job.location), None, "generica")
    t = _find_town(simple(job.description), cfg.towns)
    if t:
        return Place(t.name, t.km, "municipio", "según la descripción")
    if not loc:
        return Place("Sin municipio indicado", None, "generica")
    return None


# ─── Evaluación completa ─────────────────────────────────────────────────────

def _exclusion(job: Job, cfg: Config) -> str | None:
    if cfg.exclude is None:
        return None
    m = cfg.exclude.search(simple(job.title + " " + " ".join(job.tags)))
    return f"descartada por «{m.group(0)}» en el título" if m else None


def evaluate(job: Job, cfg: Config, today: date | None = None, quick: bool = False) -> Evaluation:
    """quick=True: solo exclusiones, antigüedad y zona (para decidir si merece leer la ficha completa)."""
    today = today or date.today()
    reasons: list[str] = []

    why = _exclusion(job, cfg)
    if why:
        reasons.append(why)
    if job.published and cfg.max_age_days and (today - job.published).days > cfg.max_age_days:
        reasons.append(f"publicada hace {(today - job.published).days} días")

    place = match_place(job, cfg)
    if place is None:
        reasons.append(f"fuera de la zona ({squash(job.location) or 'sin ubicación'})")
    elif place.kind == "municipio" and place.km is not None and place.km > cfg.max_km:
        reasons.append(f"{place.name} está a unos {place.km:g} km (máximo {cfg.max_km:g})")
    elif place.kind == "generica" and not cfg.accept_generic:
        reasons.append(f"sin municipio concreto ({place.name})")
    elif place.kind == "remoto" and not cfg.accept_remote:
        reasons.append("es teletrabajo")

    if quick or reasons:
        return Evaluation(ok=not reasons, reasons=reasons, place=place)

    schedule = classify_schedule(job.title, job.description, job.tags, cfg, today)
    if schedule.level == NO:
        reasons.append(schedule.reason or "horario no compatible")

    haystack = simple(" ".join([job.title, job.description or "", job.company or ""] + job.tags))
    profile, score = [], 0.0
    for g in cfg.profile:
        if g.regex.search(haystack):
            profile.append(g.label)
            score += g.weight
    if schedule.level == FINDE:
        score += 3
    if place and place.km is not None and place.km <= 12:
        score += 1
    return Evaluation(ok=not reasons, reasons=reasons, place=place, schedule=schedule, profile=profile, score=score)
