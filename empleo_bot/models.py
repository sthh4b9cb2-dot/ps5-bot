"""Modelo de datos de una oferta de empleo."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

SOURCE_NAMES = {
    "trabajos": "Trabajos.com",
    "randstad": "Randstad",
    "adzuna": "Adzuna",
    "infojobs": "InfoJobs",
    "jooble": "Jooble",
}


@dataclass
class Job:
    source: str                     # "trabajos" | "randstad" | "adzuna" | "infojobs" | "jooble"
    source_id: str                  # identificador de la oferta en la fuente
    title: str
    url: str
    company: str | None = None
    location: str | None = None     # "Torrejón de Ardoz, Madrid"
    description: str = ""           # texto completo o, si no se ha leído la ficha, un extracto
    published: date | None = None
    salary: str | None = None
    tags: list[str] = field(default_factory=list)   # tipo de contrato, jornada...
    has_detail: bool = False        # True si `description` es el texto completo

    @property
    def key(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def source_name(self) -> str:
        return SOURCE_NAMES.get(self.source, self.source)
