"""Acceso común a los datos. Solo el adaptador local importa el controlador SQL."""
import json
from hashlib import sha256
import os
from pathlib import Path

import pandas as pd
import streamlit as st

from src.data_validator import Draw
from src.prediction.markov import preparar_secuencia
from src.public_results import Estado, MINIMO, ResultadosPublicos
from src.runtime import exigir_local, fuente_publica, intervalo_publico, jps_autorizada, modo
from src.snapshot import MUESTRA, RAIZ, leer_snapshot, por_mes


def connect_db():
    exigir_local()
    from src.db_loader import connect_db as conectar
    return conectar()


def _columnas(df):
    df["fecha"] = pd.to_datetime(df["fecha"])
    df["anio"] = df["fecha"].dt.year
    df["hora"] = df["hora"].astype("string")
    df["numero"] = df["numero"].astype("string").str.zfill(2)
    return df


@st.cache_data(show_spinner=False, max_entries=2)
def _snapshot(contenido):
    datos, metadata = leer_snapshot(contenido)
    return _columnas(datos), metadata


def snapshot():
    fuente = fuente_publica()
    if fuente == "synthetic":
        ruta = MUESTRA
    elif fuente == "snapshot":
        ruta = RAIZ / Path(os.environ["LOTTO_SNAPSHOT"])
    else:
        raise PermissionError("La fuente activa no usa archivos.")
    with ruta.open("rb") as archivo:
        contenido = archivo.read(2_000_001)
    if len(contenido) > 2_000_000:
        raise ValueError("El archivo excede el límite de lectura.")
    return _snapshot(contenido)


@st.cache_resource(show_spinner=False, max_entries=3)
def _lector(intervalo, clave=None, _inicial=()):
    return ResultadosPublicos(intervalo, _inicial)


def lector_local(datos):
    sec = preparar_secuencia(datos)
    if (not sec.filas_validas.all() or sec.ids_repetidos.any() or sec.inversiones.any()
            or sec.datos.sorteo.diff().dropna().ne(1).any()
            or not sec.transiciones_validas[max(1, len(datos) - MINIMO + 1):].all()):
        raise ValueError("El historial local no es continuo.")
    filas = tuple(Draw(int(i), f.date(), pd.Timestamp(f"{f.date()} {h}").time(), n)
                  for i, f, h, n in sec.datos.itertuples(index=False, name=None))
    clave = sha256(pd.util.hash_pandas_object(datos).values.tobytes()).hexdigest()
    if not filas:
        raise ValueError("No hay resultados locales.")
    return _lector(intervalo_publico(), clave, filas)


def estado_jps(*, comprobar=False):
    if not jps_autorizada():
        return Estado(error="Acceso automático sin habilitar.")
    lector = _lector(intervalo_publico())
    return lector.obtener(completar=True) if comprobar else lector.consultar_cache()


def tabla_jps(estado):
    filas = [(d.draw_id, d.draw_date, d.draw_time, d.winning_number) for d in estado.sorteos]
    return _columnas(pd.DataFrame(filas, columns=["sorteo", "fecha", "hora", "numero"]))


def cargar_sorteos():
    if fuente_publica() == "manual":
        from dashboard.services.manual import registros
        return _columnas(registros())
    if fuente_publica() == "jps":
        return tabla_jps(estado_jps())
    if modo() == "demo":
        return snapshot()[0]
    from psycopg import IsolationLevel
    with connect_db() as conn:
        conn.read_only = True
        conn.isolation_level = IsolationLevel.REPEATABLE_READ
        datos = _leer_sql(conn)
    return datos


def _leer_sql(_conn):
    registros = _conn.execute("""
        SELECT draw_id, draw_date, draw_time, winning_number
        FROM public.draws
        ORDER BY draw_date, draw_time, draw_id
    """).fetchall()
    return _columnas(pd.DataFrame(registros, columns=["sorteo", "fecha", "hora", "numero"]))


def cargar_ultimo_sorteo():
    datos = cargar_sorteos()
    if datos.empty:
        return None
    return datos.iloc[-1][["sorteo", "fecha", "hora", "numero"]].to_dict()


def prospectivo(*, completo=False, solo_agenda=False):
    if modo() == "demo":
        return None, [], []
    from src.prospective.service import panel
    with connect_db() as conn:
        if solo_agenda:
            return panel(conn, solo_agenda=True)
        if completo:
            # LIMIT NULL permite paginar y filtrar todo el piloto, no solo los últimos 80.
            return panel(conn, limite=None)
        return panel(conn)


def simulacion():
    if fuente_publica() in ("jps", "manual"):
        return [], ""
    if modo() == "demo":
        return snapshot()[1]["simulacion_markov_top5"], "Informe del corte disponible"
    from src.prediction.backtest_storage import DIRECTORIO_BACKTESTING, TIPO_SIMULACION
    for ruta in sorted(DIRECTORIO_BACKTESTING.glob("*/metadatos.json"),
                       key=lambda p: p.stat().st_mtime_ns, reverse=True):
        meta = json.loads(ruta.read_text(encoding="utf-8"))
        if (meta.get("tipo") == TIPO_SIMULACION and meta.get("version") == 1
                and "markov" in meta["configuracion"]["estrategias"]):
            datos = pd.read_parquet(ruta.parent / "predicciones.parquet",
                                    columns=["fecha", "acierto_top_5"], filters=[("estrategia", "=", "markov")])
            return por_mes(datos), f"Ejecución local {meta['ejecucion'][:8]} · {meta['configuracion']['perfil']}"
    return [], ""
