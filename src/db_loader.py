import os
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.rows import dict_row

if __package__:
    from .runtime import exigir_local
    from .data_validator import MAIN_FIELDS, METADATA_FIELDS
else:
    from runtime import exigir_local
    from data_validator import MAIN_FIELDS, METADATA_FIELDS


BASE_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = BASE_DIR / "data/processed/nuevos_tiempos.csv"

SYNC_COLUMNS = {*METADATA_FIELDS, "data_source", "synced_at"}


class DatabaseConfigError(ValueError):
    """La configuración de PostgreSQL está incompleta."""


def connect_db(*, service=None):
    # Un servicio libpq aislado evita compartir las credenciales del propietario.
    exigir_local()
    if service or os.getenv("LOTTO_DB_SERVICE"):
        return psycopg.connect(service=service or os.environ["LOTTO_DB_SERVICE"], connect_timeout=5,
                               options="-c search_path=pg_catalog,public,pg_temp -c transaction_timeout=60s "
                                       "-c idle_in_transaction_session_timeout=15s -c lock_timeout=5s "
                                       "-c statement_timeout=30s")
    load_dotenv(BASE_DIR / ".env")
    settings = {
        "host": os.getenv("DB_HOST"),
        "port": os.getenv("DB_PORT"),
        "dbname": os.getenv("DB_NAME"),
        "user": os.getenv("DB_USER"),
        "password": os.getenv("DB_PASSWORD"),
    }
    if not all(settings.values()):
        raise DatabaseConfigError("Faltan variables de conexión de PostgreSQL.")
    return psycopg.connect(**settings, connect_timeout=5)


def draw_columns(conn):
    cursor = conn.execute("SELECT * FROM draws LIMIT 0")
    return {column.name for column in cursor.description}


def latest_draw_date(conn):
    return conn.execute("SELECT MAX(draw_date) FROM draws").fetchone()[0]


def draw_id_bounds(conn):
    return conn.execute("SELECT MIN(draw_id), MAX(draw_id) FROM draws").fetchone()


def read_draws_for_sync(conn, start, end, ids, columns):
    fields = ["draw_id", *MAIN_FIELDS, *(field for field in METADATA_FIELDS if field in columns)]
    lower_id = min(ids, default=None)
    upper_id = max(ids, default=None)
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            sql.SQL("""
                WITH bounds AS (
                    SELECT LEAST(MIN(draw_id), %s) AS first_id,
                           GREATEST(MAX(draw_id), %s) AS last_id
                    FROM draws
                    WHERE draw_date BETWEEN %s AND %s
                )
                SELECT {} FROM draws, bounds
                WHERE draw_id BETWEEN bounds.first_id AND bounds.last_id
            """).format(sql.SQL(", ").join(map(sql.Identifier, fields))),
            (lower_id, upper_id, start, end),
        )
        return {row["draw_id"]: row for row in cursor}


def draw_ids_around_range(conn, start, end):
    rows = conn.execute(
        """
        (SELECT draw_id FROM draws WHERE draw_date < %s
         ORDER BY draw_date DESC, draw_time DESC, draw_id DESC LIMIT 1)
        UNION ALL
        (SELECT draw_id FROM draws WHERE draw_date > %s
         ORDER BY draw_date, draw_time, draw_id LIMIT 1)
        """,
        (start, end),
    )
    return {row[0] for row in rows}


def lock_draws_for_sync(conn):
    exigir_local()
    conn.execute("SET LOCAL lock_timeout = '5s'")
    # Mantiene estable la comparación frente a otras sincronizaciones y al cargador CSV.
    if conn.execute("""
        SELECT has_function_privilege(to_regprocedure('public.prospective_sync_lock()'), 'EXECUTE')
    """).fetchone()[0]:
        conn.execute("SELECT public.prospective_sync_lock()")
    else:
        conn.execute("LOCK TABLE public.draws IN SHARE ROW EXCLUSIVE MODE")


def write_synced_draws(conn, new_draws, enrichments):
    exigir_local()
    with conn.cursor() as cursor:
        if new_draws:
            fields = ("draw_id", *MAIN_FIELDS, "description", *METADATA_FIELDS)
            insert = sql.SQL("""
                INSERT INTO draws ({}, data_source, synced_at)
                VALUES ({}, 'jps_api', CURRENT_TIMESTAMP)
            """).format(
                sql.SQL(", ").join(map(sql.Identifier, fields)),
                sql.SQL(", ").join(map(sql.Placeholder, fields)),
            )
            cursor.executemany(insert, map(asdict, new_draws))
        if enrichments:
            fields = [
                sql.SQL("{0} = COALESCE({0}, {1})").format(
                    sql.Identifier(field), sql.Placeholder(field)
                )
                for field in METADATA_FIELDS
            ]
            update = sql.SQL("""
                UPDATE draws
                SET {}, data_source = COALESCE(data_source, 'jps_api_enrichment'),
                    synced_at = CURRENT_TIMESTAMP
                WHERE draw_id = %(draw_id)s
            """).format(sql.SQL(", ").join(fields))
            cursor.executemany(update, map(asdict, enrichments))


def cargar_datos():
    exigir_local()
    print("\n=== LOTTOLAB CR - DATABASE LOADER ===\n")

    df = pd.read_csv(
        CSV_PATH,
        dtype={"numero": "string"},
        keep_default_na=False,
    )

    print(f"Registros leidos del CSV: {len(df)}")

    registros = [
        (
            int(fila.sorteo),
            fila.fecha,
            fila.hora,
            str(fila.numero),
            fila.descripcion,
        )
        for fila in df.itertuples(index=False)
    ]

    consulta = """
        INSERT INTO draws (
            draw_id,
            draw_date,
            draw_time,
            winning_number,
            description
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (draw_id) DO NOTHING;
    """

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.executemany(consulta, registros)

            cursor.execute("SELECT COUNT(*) FROM draws;")
            total = cursor.fetchone()[0]

    print(f"Registros enviados: {len(registros)}")
    print(f"Total de registros en PostgreSQL: {total}")
    print("\nCarga finalizada correctamente.")


if __name__ == "__main__":
    cargar_datos()
