"""Validación de lotes JPS compartida por el lector público y el sincronizador local."""
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date

from .data_validator import MAIN_FIELDS, METADATA_FIELDS, Draw, api_draw_id, normalize_api_draw


@dataclass
class Download:
    count: int = 0
    draws: dict[int, Draw] = field(default_factory=dict)
    seen: set[int] = field(default_factory=set)
    duplicates: Counter[int] = field(default_factory=Counter)
    invalid: list[str] = field(default_factory=list)
    invalid_metadata: list[str] = field(default_factory=list)
    conflicts: dict[int, str] = field(default_factory=dict)
    empty_blocks: list[tuple[date, date]] = field(default_factory=list)

    def add(self, raw, start, end):
        self.count += 1
        draw_id = api_draw_id(raw)
        if draw_id is not None:
            if draw_id in self.seen:
                self.duplicates[draw_id] += 1
            self.seen.add(draw_id)
        label = f"Sorteo {draw_id}" if draw_id is not None else f"Registro {self.count} ({start} a {end})"
        try:
            draw, malformed = normalize_api_draw(raw, start, end)
        except ValueError as error:
            self.invalid.append(f"{label} · {error}")
            return
        if malformed:
            self.invalid_metadata.append(f"{label} · {', '.join(malformed)}")
        if draw_id in self.conflicts:
            return

        previous = self.draws.get(draw_id)
        if previous is not None:
            fields = (*MAIN_FIELDS, *METADATA_FIELDS, "description")
            differences = [
                name for name in fields
                if getattr(previous, name) is not None
                and getattr(draw, name) is not None
                and getattr(previous, name) != getattr(draw, name)
            ]
            if differences:
                self.conflicts[draw_id] = f"duplicados JPS difieren en {', '.join(differences)}"
                del self.draws[draw_id]
                return
            draw = replace(previous, **{
                name: getattr(draw, name)
                for name in (*METADATA_FIELDS, "description")
                if getattr(previous, name) is None
            })
        self.draws[draw_id] = draw
