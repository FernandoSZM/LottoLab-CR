"""Archivo administrativo independiente de JPS, los ejemplos y el piloto."""
import csv
import json
from hashlib import sha256
from contextlib import closing
from datetime import datetime
from io import StringIO
import os
import sqlite3
import time
from urllib.parse import urlsplit

import pandas as pd
import streamlit as st

from src.data_validator import COSTA_RICA, normalize_api_draw
from src.runtime import fuente_publica, exigir_local
from src.prospective.calendar import FUENTE_OFICIAL, MARGEN, VIGENCIA
from src.public_results import MINIMO, ANTIGUEDAD
from src.prediction.markov import preparar_secuencia
from src.snapshot import RAIZ

RUTA = RAIZ / "data/manual/historial.sqlite3"
CAMPOS = ["sorteo", "fecha", "hora", "numero", "procedencia"]


def habilitado():
    return fuente_publica() == "manual" or (fuente_publica() is None and bool(os.getenv("LOTTO_MANUAL_SERVICE")))


def configurado():
    return habilitado() and bool(os.getenv("LOTTO_ADMIN_ISSUER") and os.getenv("LOTTO_ADMIN_SUB"))


def autorizado():
    return (configurado() and getattr(st.user, "is_logged_in", False)
            and st.user.get("iss") == os.environ["LOTTO_ADMIN_ISSUER"]
            and st.user.get("sub") == os.environ["LOTTO_ADMIN_SUB"]
            and st.user.get("exp", 0) > time.time())


def registros(*, respaldo=False):
    if fuente_publica() != "manual" or (respaldo and not autorizado()):
        raise PermissionError
    campos = CAMPOS if respaldo else CAMPOS[:4]
    if not RUTA.exists():
        return pd.DataFrame(columns=campos)
    with closing(sqlite3.connect(RUTA.as_uri() + "?mode=ro", uri=True)) as db:
        return pd.read_sql_query(f"SELECT {','.join(campos)} FROM resultados ORDER BY sorteo", db)


def validar(contenido):
    if not contenido or len(contenido) > 2_000_000:
        raise ValueError
    lector = csv.DictReader(StringIO(contenido.decode("utf-8-sig")), strict=True)
    if lector.fieldnames != CAMPOS:
        raise ValueError
    ahora = datetime.now(COSTA_RICA)
    filas = []
    for r in lector:
        if None in r or not all(r.values()):
            raise ValueError
        fuente = r["procedencia"].strip()
        url = urlsplit(fuente)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or len(fuente) > 500 or any(c.isspace() for c in fuente)):
            raise ValueError
        instante = datetime.strptime(f"{r['fecha']} {r['hora']}", "%Y-%m-%d %H:%M:%S")
        if instante.replace(tzinfo=COSTA_RICA) > ahora:
            raise ValueError
        d, _ = normalize_api_draw(dict(numeroSorteo=r["sorteo"], numero=r["numero"],
                                       fecha=instante.isoformat()), instante.date(), instante.date())
        filas.append((d.draw_id, str(d.draw_date), str(d.draw_time), d.winning_number, fuente))
    if not filas:
        raise ValueError
    return sorted(filas)


def importar(contenido):
    if not autorizado():
        raise PermissionError
    filas = validar(contenido)
    if fuente_publica() is None:
        guardar_pg({"tipo": "importacion", "filas": filas}, contenido)
        return len(filas)
    RUTA.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(RUTA)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS resultados (
            sorteo INTEGER PRIMARY KEY, fecha TEXT NOT NULL, hora TEXT NOT NULL,
            numero TEXT NOT NULL, procedencia TEXT NOT NULL, UNIQUE(fecha,hora))""")
        db.execute("BEGIN IMMEDIATE")
        anterior = db.execute("SELECT sorteo,fecha,hora FROM resultados ORDER BY sorteo DESC LIMIT 1").fetchone()
        for fila in filas:
            if anterior and (fila[0] != anterior[0] + 1 or fila[1:3] <= anterior[1:3]):
                raise ValueError
            anterior = fila
        db.executemany("INSERT INTO resultados VALUES (?,?,?,?,?)", filas)
    return len(filas)


def identidad():
    if not autorizado():
        raise PermissionError
    return json.dumps([st.user["iss"], st.user["sub"]])


def guardar_pg(evento, evidencia):
    exigir_local()
    actor = identidad()
    from src.db_loader import connect_db
    with connect_db(service=os.environ["LOTTO_MANUAL_SERVICE"]) as conn:
        if not conn.execute("""SELECT pg_has_role(current_user,'lottolab_manual','USAGE')
             AND NOT has_table_privilege('public.draws','INSERT,UPDATE,DELETE,TRUNCATE')
             AND NOT has_schema_privilege('public','CREATE')""").fetchone()[0]:
            raise PermissionError
        conn.execute("SELECT public.manual_record(%s,%s::jsonb,%s)",
                     (actor, json.dumps(evento), evidencia))


def huella(datos):
    return sha256(datos[CAMPOS[:4]].to_csv(index=False).encode()).hexdigest()


def acreditar(datos, sorteo, numero, instante, objetivo, fuente, evidencia):
    actor = identidad()
    ahora = datetime.now(COSTA_RICA)
    sec = preparar_secuencia(datos)
    ultimo = datos.iloc[-1]
    if (not FUENTE_OFICIAL.fullmatch(fuente) or not 0 < len(evidencia) <= 2_000_000
            or len(datos) < MINIMO or not sec.filas_validas.all()
            or sec.datos.sorteo.diff().dropna().ne(1).any()
            or not sec.transiciones_validas[1-MINIMO:].all()
            or sorteo != ultimo.sorteo or numero != ultimo.numero
            or instante != sec.instantes.iloc[-1].to_pydatetime().replace(tzinfo=COSTA_RICA)
            or not instante <= ahora <= instante + ANTIGUEDAD or objetivo <= ahora + MARGEN):
        raise ValueError
    evento = dict(tipo="acreditacion", sorteo=sorteo, numero=numero, fuente=fuente,
                  instante=instante.replace(tzinfo=None).isoformat(), historial=huella(datos),
                  comprobacion=ahora.isoformat(), objetivo=objetivo.isoformat(),
                  vence=min(ahora + VIGENCIA, objetivo - MARGEN).isoformat())
    if fuente_publica() is None:
        guardar_pg(evento, evidencia)
    else:
        with closing(sqlite3.connect(RUTA)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS constancias(actor TEXT, payload TEXT, evidencia BLOB)")
            db.execute("INSERT INTO constancias VALUES (?,?,?)", (actor, json.dumps(evento), evidencia))


def constancia(datos):
    if not habilitado() or datos.empty:
        return None
    if fuente_publica() is None:
        from dashboard.services.database import connect_db
        with connect_db() as db:
            db.read_only = True
            row = db.execute("""SELECT payload FROM public.manual_events
                WHERE payload->>'tipo'='acreditacion' ORDER BY id DESC LIMIT 1""").fetchone()
        evento = row[0] if row else None
    else:
        if not RUTA.exists():
            return None
        with closing(sqlite3.connect(RUTA.as_uri()+"?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='constancias'").fetchone():
                return None
            row = db.execute("SELECT payload FROM constancias ORDER BY rowid DESC LIMIT 1").fetchone()
        evento = json.loads(row[0]) if row else None
    if evento and evento["historial"] == huella(datos):
        inicio = datetime.fromisoformat(evento["comprobacion"])
        vence = datetime.fromisoformat(evento["vence"])
        if inicio <= datetime.now(COSTA_RICA) < vence <= inicio + VIGENCIA:
            return evento
    return None
