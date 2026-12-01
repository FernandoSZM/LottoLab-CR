
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from itertools import chain, islice, pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = BASE_DIR / "data/processed/nuevos_tiempos.csv"
COSTA_RICA = ZoneInfo("America/Costa_Rica")
MAIN_FIELDS = ("draw_date", "draw_time", "winning_number")
METADATA_FIELDS = (
    "mega_number", "is_reventado", "ball_color", "prize_multiplier",
    "draw_status", "valid_until",
)
DRAW_SLOTS = {"manana", "mediaTarde", "tarde"}
ISO_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"


@dataclass(frozen=True)
class Draw:
    draw_id: int
    draw_date: date
    draw_time: time
    winning_number: str
    description: str | None = None
    mega_number: str | None = None
    is_reventado: bool | None = None
    ball_color: str | None = None
    prize_multiplier: Decimal | None = None
    draw_status: int | None = None
    valid_until: date | None = None


def api_draw_slots(days):
    """Recorre los sorteos presentes, incluidos turnos adicionales de la API."""
    for day in days:
        for slot, value in day.items():
            if slot == "dia":
                continue
            entries = value if isinstance(value, list) else [value]
            if slot in DRAW_SLOTS:
                yield from (entry for entry in entries if entry is not None)
            else:
                yield from (
                    entry for entry in entries
                    if isinstance(entry, dict) and {"numeroSorteo", "fecha", "numero"} & entry.keys()
                )


def api_draw_id(raw):
    if not isinstance(raw, dict):
        return None
    value = raw.get("numeroSorteo")
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value.strip()):
        value = int(value)
    if type(value) is int and 0 < value <= 2**63 - 1:
        return value
    return None


def normalize_number(value):
    if type(value) is int and 0 <= value <= 99:
        return f"{value:02d}"
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,2}", value.strip()):
        return value.strip().zfill(2)
    raise ValueError("se esperaba un número entre 00 y 99")


def _iso_timestamp(value):
    if not isinstance(value, str) or not re.match(
        rf"^{ISO_DATE}[Tt ][0-9]{{2}}:[0-9]{{2}}", value
    ):
        raise ValueError("fecha debe incluir una fecha y hora ISO 8601")
    return datetime.fromisoformat(value)


def _draw_timestamp(value):
    try:
        moment = _iso_timestamp(value)
        return moment if moment.tzinfo is None else moment.astimezone(COSTA_RICA)
    except (ValueError, OverflowError):
        raise ValueError("fecha contiene una fecha u hora inválida") from None


def _boolean(value):
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        option = value.strip().lower()
        if option in {"1", "true", "s", "sí", "si"}:
            return True
        if option in {"0", "false", "n", "no"}:
            return False
    raise ValueError


def _text(value):
    if isinstance(value, str) and "\x00" not in value:
        return value.strip()
    if type(value) is int:
        return str(value)
    if type(value) is bool:
        return str(value).lower()
    raise ValueError


def _numeric(value):
    if type(value) not in (int, float, str, Decimal):
        raise ValueError
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError from None
    if not number.is_finite() or number.adjusted() >= 131072 or number.as_tuple().exponent < -16383:
        raise ValueError
    return number


def _status_code(value):
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        value = int(value)
    if type(value) is int and -(2**31) <= value < 2**31:
        return value
    raise ValueError


def _validity_date(value):
    if not isinstance(value, str):
        raise ValueError
    value = value.strip()
    if re.fullmatch(ISO_DATE, value):
        return date.fromisoformat(value)
    return _iso_timestamp(value).date()


OPTIONAL_API_FIELDS = {
    "description": ("descripcionBolita", _text),
    "mega_number": ("meganNumero", normalize_number),
    "is_reventado": ("in_reventado", _boolean),
    "ball_color": ("colorBolita", _text),
    "prize_multiplier": ("porcentaje", _numeric),
    "draw_status": ("estado", _status_code),
    "valid_until": ("vigencia", _validity_date),
}


def normalize_api_draw(raw, start: date, end: date) -> tuple[Draw, list[str]]:
    """Valida el resultado central y devuelve los metadatos malformados aparte."""
    draw_id = api_draw_id(raw)
    if draw_id is None:
        raise ValueError("numeroSorteo inválido o ausente")
    moment = _draw_timestamp(raw.get("fecha"))
    if not start <= moment.date() <= end:
        raise ValueError("fecha fuera del bloque consultado")
    try:
        number = normalize_number(raw.get("numero"))
    except ValueError:
        raise ValueError("numero ganador inválido o ausente") from None

    metadata = {}
    malformed = []
    for field, (api_field, parse) in OPTIONAL_API_FIELDS.items():
        value = raw.get(api_field)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        try:
            metadata[field] = parse(value)
        except ValueError:
            malformed.append(api_field)
    return Draw(draw_id, moment.date(), moment.time(), number, **metadata), malformed


def missing_id_ranges(ids):
    """Devuelve intervalos inclusivos sin enumerar todos los IDs ausentes."""
    return [
        (left + 1, right - 1)
        for left, right in pairwise(sorted(set(ids)))
        if right > left + 1
    ]


def validar_datos():
    df = pd.read_csv(
        CSV_PATH,
        dtype={"numero": "string"}
    )

    print("\n=== LOTTOLAB CR - DATA QUALITY REPORT ===\n")

    print(f"Total de registros: {len(df)}")

    # 1. Valores nulos
    print("\n1. VALORES NULOS")
    print(df.isna().sum())

    # 2. Sorteos duplicados
    duplicados = df["sorteo"].duplicated().sum()
    print(f"\n2. SORTEOS DUPLICADOS: {duplicados}")

    # 3. Validacion de numeros
    formato_valido = df["numero"].str.fullmatch(r"[0-9]{2}").fillna(False)
    rango_valido = pd.to_numeric(
        df["numero"], errors="coerce"
    ).between(0, 99)

    numeros_invalidos = (~(formato_valido & rango_valido)).sum()
    print(f"\n3. NUMEROS INVALIDOS: {numeros_invalidos}")

    # 4. Continuidad de sorteos
    intervalos = missing_id_ranges(df["sorteo"].dropna().astype(int))
    total_faltantes = sum(ultimo - primero + 1 for primero, ultimo in intervalos)
    faltantes = chain.from_iterable(range(primero, ultimo + 1) for primero, ultimo in intervalos)

    print(f"\n4. IDENTIFICADORES FALTANTES: {total_faltantes}")
    print(f"Primeros faltantes: {list(islice(faltantes, 20))}")

    # 5. Distribucion anual
    df["fecha"] = pd.to_datetime(df["fecha"], errors="coerce")

    print(f"\n5. FECHAS INVALIDAS: {df['fecha'].isna().sum()}")

    print("\n6. SORTEOS POR ANO")
    print(df.groupby(df["fecha"].dt.year).size())

    # 7. Dias sin registros
    fechas = df["fecha"].dropna().dt.normalize()
    calendario = pd.date_range(fechas.min(), fechas.max())
    dias_sin_sorteos = calendario.difference(
        pd.DatetimeIndex(fechas.unique())
    )

    print(f"\n7. DIAS SIN REGISTROS: {len(dias_sin_sorteos)}")
    print("Primeros dias sin registros:")
    print(dias_sin_sorteos[:20].strftime("%Y-%m-%d").tolist())

    print("\n=== FIN DEL REPORTE ===")


if __name__ == "__main__":
    validar_datos()
