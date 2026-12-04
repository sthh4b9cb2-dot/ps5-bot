"""Carga y validación de empleo.yaml."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .text import keyword_regex, simple

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Municipios que también son nombre de provincia: "Coslada, Madrid" no es Madrid capital.
PROVINCE_NAMES = {"madrid", "guadalajara"}


@dataclass
class Town:
    name: str
    km: float
    regex: re.Pattern

    @property
    def is_province_name(self) -> bool:
        return simple(self.name) in PROVINCE_NAMES


@dataclass
class ProfileGroup:
    label: str
    weight: int
    regex: re.Pattern


@dataclass
class Config:
    base: str
    max_km: float
    accept_generic: bool
    accept_remote: bool
    towns: list[Town]
    accept_probable: bool
    accept_friday: bool
    exclude: re.Pattern | None
    profile: list[ProfileGroup]
    max_notifications: int
    max_age_days: float
    interval_minutes: float
    request_pause: float
    queries: list[str]
    sources: dict[str, dict]
    user_agent: str = DEFAULT_UA
    path: Path | None = None
    extra: dict = field(default_factory=dict)

    def source(self, name: str) -> dict | None:
        """Ajustes de una fuente, o None si está desactivada."""
        s = self.sources.get(name)
        if s is None or not s.get("activo", True):
            return None
        return s


def _town_regex(name: str, aliases: list[str]) -> re.Pattern:
    variants = {simple(name)} | {simple(a) for a in aliases}
    variants = sorted((v for v in variants if v), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(v) for v in variants) + r")\b")


def load_config(path: str | os.PathLike) -> Config:
    path = Path(path)
    with path.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    ub = raw.get("ubicacion") or {}
    aliases = ub.get("alias") or {}
    towns = []
    for name, km in (ub.get("municipios") or {}).items():
        try:
            km = float(km)
        except (TypeError, ValueError):
            raise ValueError(f"empleo.yaml: la distancia de '{name}' debe ser un número de km") from None
        towns.append(Town(name=name, km=km, regex=_town_regex(name, list(aliases.get(name) or []))))
    if not towns:
        raise ValueError("empleo.yaml: falta la lista ubicacion.municipios")
    unknown = set(aliases) - {t.name for t in towns}
    if unknown:
        raise ValueError(f"empleo.yaml: alias de municipios que no están en la lista: {', '.join(sorted(unknown))}")
    # Los nombres largos primero ("San Fernando de Henares" antes que otros más cortos)
    towns.sort(key=lambda t: len(t.name), reverse=True)

    profile = []
    for g in raw.get("perfil") or []:
        rx = keyword_regex(list(g.get("palabras") or []))
        if rx is not None:
            profile.append(ProfileGroup(label=str(g.get("etiqueta") or "Encaja con tu perfil"),
                                        weight=int(g.get("peso", 1)), regex=rx))

    hor = raw.get("horario") or {}
    av = raw.get("avisos") or {}
    sources = {k: (v or {}) for k, v in (raw.get("fuentes") or {}).items()}
    queries = [str(q) for q in (raw.get("consultas") or ["fin de semana"]) if str(q).strip()]

    return Config(
        base=str(ub.get("base") or "Alcalá de Henares"),
        max_km=float(ub.get("distancia_max_km", 25)),
        accept_generic=bool(ub.get("aceptar_ubicacion_generica", True)),
        accept_remote=bool(ub.get("aceptar_teletrabajo", True)),
        towns=towns,
        accept_probable=bool(hor.get("avisar_probables", True)),
        accept_friday=bool(hor.get("aceptar_viernes", True)),
        exclude=keyword_regex(list(raw.get("excluir") or [])),
        profile=profile,
        max_notifications=max(1, int(av.get("max_por_ejecucion", 8))),
        max_age_days=float(av.get("antiguedad_max_dias", 21)),
        interval_minutes=float(raw.get("intervalo_minutos", 60)),
        request_pause=float(raw.get("pausa_entre_peticiones_segundos", 3)),
        queries=queries,
        sources=sources,
        user_agent=raw.get("user_agent") or DEFAULT_UA,
        path=path,
        extra=raw,
    )
