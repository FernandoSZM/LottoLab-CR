
import pandas as pd
import streamlit as st
from psycopg import IsolationLevel

from src.db_loader import connect_db


def cargar_sorteos():
    """Detecta inserciones de otros procesos en cada ejecución de Streamlit."""
    with connect_db() as conn:
        conn.read_only = True
        conn.isolation_level = IsolationLevel.REPEATABLE_READ
        revision = conn.execute("SELECT COUNT(*), MAX(draw_id) FROM draws").fetchone()
        return _historial_cacheado(revision, conn)


@st.cache_data(ttl=300, max_entries=4)
def _historial_cacheado(revision, _conn):
    registros = _conn.execute("""
        SELECT draw_id, draw_date, draw_time, winning_number
        FROM draws
        ORDER BY draw_date, draw_time, draw_id
    """).fetchall()

    columnas = ["sorteo", "fecha", "hora", "numero"]

    df = pd.DataFrame(registros, columns=columnas)

    df["fecha"] = pd.to_datetime(df["fecha"])
    df["anio"] = df["fecha"].dt.year

    return df


def cargar_ultimo_sorteo():
    """Obtiene el último sorteo registrado en PostgreSQL."""
    with connect_db() as conn:
        registro = conn.execute("""
            SELECT draw_id, draw_date, draw_time, winning_number
            FROM draws
            ORDER BY draw_date DESC, draw_time DESC, draw_id DESC
            LIMIT 1
        """).fetchone()

    if registro is None:
        return None

    return {
        "sorteo": registro[0],
        "fecha": registro[1],
        "hora": registro[2],
        "numero": registro[3],
    }
