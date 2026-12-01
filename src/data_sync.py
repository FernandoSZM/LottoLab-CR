import argparse
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

import psycopg
import requests

from . import db_loader
from .data_validator import (
    COSTA_RICA,
    MAIN_FIELDS,
    METADATA_FIELDS,
    Draw,
    api_draw_id,
    api_draw_slots,
    missing_id_ranges,
    normalize_api_draw,
)
from .jps_client import JPSClient, JPSError


DEFAULT_BLOCK_DAYS = 30
AUDIT_DIR = Path(__file__).resolve().parent.parent / "data" / "audit" / "jps"


class SyncError(RuntimeError):
    """La sincronización no pudo completarse."""


def _archive_response(start, end, downloaded_at, body):
    timestamp = downloaded_at.strftime("%Y%m%dT%H%M%S.%fZ")
    filename = f"{timestamp}_{start}_{end}_{sha256(body).hexdigest()}.json"
    try:
        AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=AUDIT_DIR, prefix=".jps-") as folder:
            temporary = Path(folder) / "response.json"
            temporary.write_bytes(body)
            temporary.replace(AUDIT_DIR / filename)
    except OSError:
        raise SyncError(f"No se pudo guardar la auditoría JPS del {start} al {end}.") from None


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


@dataclass
class SyncReport:
    start: date
    end: date
    download: Download
    existing: int
    new: list[Draw]
    enrichments: list[Draw]
    discrepancies: dict[int, str]
    preexisting_gaps: list[tuple[int, int]]
    new_gaps: list[tuple[int, int]]
    applied: bool = False

    @property
    def blocked(self):
        return bool(
            self.discrepancies or self.download.invalid or self.new_gaps
            or self.download.empty_blocks
        )

    @property
    def gaps(self):
        return sorted(self.preexisting_gaps + self.new_gaps)


def date_blocks(start, end, size):
    while start <= end:
        block_end = start + timedelta(days=min(size - 1, (end - start).days))
        yield start, block_end
        if block_end == end:
            return
        start = block_end + timedelta(days=1)


def _download(client, start, end, block_days):
    download = Download()
    for index, (first, last) in enumerate(date_blocks(start, end, block_days)):
        if index:
            sleep(1)
        days = client.historical(first, last)
        if not days:
            download.empty_blocks.append((first, last))
        for raw in api_draw_slots(days):
            download.add(raw, first, last)
    return download


def _compare(download, stored, start, end, existing_id_bounds):
    new = []
    enrichments = []
    discrepancies = download.conflicts.copy()
    for draw_id, draw in sorted(download.draws.items()):
        current = stored.get(draw_id)
        if current is None:
            new.append(draw)
            continue

        main_differences = [
            name for name in MAIN_FIELDS if current[name] != getattr(draw, name)
        ]
        metadata_differences = [
            name for name in METADATA_FIELDS
            if current.get(name) is not None and getattr(draw, name) is not None
            and current[name] != getattr(draw, name)
        ]
        differences = main_differences + metadata_differences
        if differences:
            discrepancies[draw_id] = f"PostgreSQL y JPS difieren en {', '.join(differences)}"
        elif any(current.get(name) is None and getattr(draw, name) is not None
                 for name in METADATA_FIELDS):
            enrichments.append(draw)

    for draw_id, current in stored.items():
        if start <= current["draw_date"] <= end and draw_id not in download.seen:
            discrepancies[draw_id] = "figura en PostgreSQL y no llegó en el rango JPS"

    projected_ids = set(stored) | {draw.draw_id for draw in new}
    preexisting_gaps = []
    new_gaps = []
    lower, upper = existing_id_bounds
    for first, last in missing_id_ranges(projected_ids):
        # Dentro de los límites previos, los IDs ausentes ya faltaban en PostgreSQL.
        if lower is not None and lower <= first <= last <= upper:
            preexisting_gaps.append((first, last))
        else:
            new_gaps.append((first, last))
    return SyncReport(
        start, end, download, len(stored.keys() & download.seen), new, enrichments,
        discrepancies, preexisting_gaps, new_gaps,
    )


def _check_migration(columns):
    if not db_loader.SYNC_COLUMNS <= columns:
        raise SyncError("Para aplicar cambios, ejecuta primero sql/06_draw_sync_metadata.sql.")


def sync(client, *, start=None, end=None, block_days=DEFAULT_BLOCK_DAYS, apply=False):
    if block_days < 1:
        raise SyncError("El tamaño de bloque debe ser mayor que cero.")
    if end is None:
        end = datetime.now(COSTA_RICA).date()
    if start is not None and start > end:
        raise SyncError("La fecha inicial debe ser anterior o igual a la final.")

    # La descarga ocurre fuera de cualquier transacción de PostgreSQL.
    if apply or start is None:
        with db_loader.connect_db() as conn:
            conn.read_only = True
            if apply:
                _check_migration(db_loader.draw_columns(conn))
            if start is None:
                start = db_loader.latest_draw_date(conn)

    if start is None:
        raise SyncError("La tabla draws está vacía. Indica --start-date para iniciar el historial.")
    if start > end:
        raise SyncError("El rango termina antes de la última fecha guardada. Indica --start-date.")

    download = _download(client, start, end, block_days)
    with db_loader.connect_db() as conn:
        if apply:
            db_loader.lock_draws_for_sync(conn)
        else:
            conn.read_only = True
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        columns = db_loader.draw_columns(conn)
        if apply:
            _check_migration(columns)
        nearby_ids = db_loader.draw_ids_around_range(conn, start, end)
        stored = db_loader.read_draws_for_sync(conn, start, end, download.seen | nearby_ids, columns)
        report = _compare(download, stored, start, end, db_loader.draw_id_bounds(conn))
        if apply and not report.blocked:
            if report.new or report.enrichments:
                db_loader.write_synced_draws(conn, report.new, report.enrichments)
            report.applied = True
    return report


def _print_report(report):
    if report.blocked:
        print("Sincronización bloqueada por los controles de calidad")
        print("Los contadores de nuevos y enriquecidos describen cambios propuestos")
    elif report.applied:
        print("Sincronización aplicada")
    else:
        print("Simulación de sincronización")
    print(f"Rango consultado del {report.start} al {report.end}, inclusive")
    print(f"Registros descargados · {report.download.count}")
    print(f"Nuevos · {len(report.new)}")
    print(f"Existentes · {report.existing}")
    print(f"Enriquecidos · {len(report.enrichments)}")
    print(f"Inválidos · {len(report.download.invalid)}")
    print(f"Registros con metadatos inválidos · {len(report.download.invalid_metadata)}")
    print(f"Duplicados adicionales · {sum(report.download.duplicates.values())}")
    print(f"Discrepancias · {len(report.discrepancies)}")
    print(f"Bloques con respuesta vacía · {len(report.download.empty_blocks)}")

    for line in report.download.invalid:
        print(f"  Inválido · {line}")
    for line in report.download.invalid_metadata:
        print(f"  Metadatos inválidos · {line}")
    for draw_id, repetitions in sorted(report.download.duplicates.items()):
        print(f"  Duplicado · sorteo {draw_id}, {repetitions} copia(s) adicionales")
    for draw_id, detail in sorted(report.discrepancies.items()):
        print(f"  Discrepancia · sorteo {draw_id}, {detail}")
    for first, last in report.download.empty_blocks:
        print(f"  Respuesta vacía · {first} a {last}")
    for label, gaps in (
        ("Huecos preexistentes", report.preexisting_gaps),
        ("Huecos nuevos", report.new_gaps),
    ):
        print(f"{label} · {sum(last - first + 1 for first, last in gaps)} IDs")
        for first, last in gaps:
            interval = str(first) if first == last else f"{first} a {last}"
            print(f"  {label} · {interval}")


def _cli_date(value):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Usa el formato de fecha YYYY-MM-DD.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sincroniza los sorteos de Nuevos Tiempos con la JPS.")
    parser.add_argument("--start-date", type=_cli_date, help="Fecha inicial inclusiva. Por defecto, la última guardada.")
    parser.add_argument("--end-date", type=_cli_date, help="Fecha final inclusiva. Por defecto, hoy en Costa Rica.")
    parser.add_argument("--block-days", type=int, default=DEFAULT_BLOCK_DAYS, help="Días por consulta. Por defecto, 30.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Simula los cambios. Es el modo predeterminado.")
    mode.add_argument("--apply", action="store_true", help="Aplica la sincronización en PostgreSQL.")
    args = parser.parse_args(argv)

    try:
        with requests.Session() as session:
            report = sync(
                JPSClient(session, archive=_archive_response), start=args.start_date, end=args.end_date,
                block_days=args.block_days, apply=args.apply,
            )
    except (SyncError, JPSError, db_loader.DatabaseConfigError) as error:
        print(f"Error · {error}", file=sys.stderr)
        return 1
    except psycopg.Error as error:
        # Los mensajes de psycopg pueden incluir datos de conexión y el SQL ejecutado.
        print(f"Error de PostgreSQL · {type(error).__name__}", file=sys.stderr)
        return 1
    _print_report(report)
    return 2 if report.blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
