from dataclasses import astuple

import pandas as pd
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.runtime import exigir_local
from src.prediction.backtest_metrics import TOPS, intervalo_wilson
from src.prediction.markov import COLUMNAS_SORTEO
from src.prospective import calendar
from src.prospective.engine import DEFINICION, EXPERIMENTO, PRIMER_SORTEO, ErrorProspectivo, pronosticar_corte
from src.prospective.reviews import evaluar_pendientes, revisar
from src.prospective.transaction import _iniciar
from src.prospective.verification import huella, manifiesto, verificar_lote


def _objetivo(cursor, calendar_id=None):
    if calendar_id is None:
        cursor.execute("SELECT (public.prospective_next()).calendar_id AS calendar_id")
        calendar_id = cursor.fetchone()["calendar_id"]
    cursor.execute("""
        SELECT calendar_id, target_at AT TIME ZONE 'America/Costa_Rica' AS target_local,
               target_at, predecessor_draw_id, expected_draw_id, verified_at, valid_until,
               source_url, evidence_sha256
        FROM public.prospective_calendar
        WHERE calendar_id = %s
    """, (calendar_id,))
    return cursor.fetchone()


def inspeccionar_objetivo(conn):
    _iniciar(conn)
    with conn.cursor(row_factory=dict_row) as cursor:
        return _objetivo(cursor)


def consultar_calendario(conn):
    _iniciar(conn)
    fila = conn.execute("""
        SELECT draw_id,(draw_date+draw_time) AT TIME ZONE 'America/Costa_Rica',winning_number
        FROM public.draws WHERE draw_id=(SELECT max(draw_id) FROM public.draws)
          AND data_source IN ('jps_api','jps_api_enrichment')
          AND synced_at BETWEEN ((draw_date+draw_time) AT TIME ZONE 'America/Costa_Rica') AND clock_timestamp()
    """).fetchone()
    conn.rollback()  # Nunca mantener bloqueos durante una descarga.
    if not fila:
        raise ErrorProspectivo("Falta el último resultado oficial sincronizado.")
    return calendar.verificar(*fila)


def registrar_constancia(conn, constancia, *, aplicar=False):
    _iniciar(conn, aplicar=aplicar)
    valores = astuple(constancia)
    buscar = """
        SELECT calendar_id FROM public.prospective_calendar
        WHERE target_at = %s AND predecessor_draw_id = %s AND expected_draw_id = %s
            AND status = %s AND verified_at = %s AND valid_until = %s AND source_url = %s
            AND evidence_sha256 = %s AND cover_sha256 = %s AND special_time = %s
    """
    anterior = conn.execute(buscar, valores).fetchone()
    if anterior:
        return {"estado": "registrada", "calendar_id": anterior[0]}
    ahora = conn.execute("SELECT clock_timestamp()").fetchone()[0]
    if not constancia.verificada <= ahora < constancia.vence:
        raise ErrorProspectivo("La constancia aún no es válida o ya venció.")
    if constancia.estado == "programado" and constancia.objetivo <= ahora + calendar.MARGEN:
        raise ErrorProspectivo("No queda el margen de seguridad de 15 minutos.")
    if not conn.execute("""
        SELECT 1 FROM public.draws WHERE draw_id=%s AND draw_id=(SELECT max(draw_id) FROM public.draws)
          AND data_source IN ('jps_api','jps_api_enrichment') AND synced_at <= clock_timestamp()
    """, (constancia.anterior,)).fetchone():
        raise ErrorProspectivo("Falta sincronizar el sorteo anterior de la constancia.")
    if not aplicar:
        return {"estado": "dry-run", "calendar_id": None}
    fila = conn.execute("""
        INSERT INTO public.prospective_calendar
            (target_at, predecessor_draw_id, expected_draw_id, status, verified_at, valid_until, source_url, evidence_sha256, cover_sha256, special_time)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT prospective_calendar_revision DO NOTHING RETURNING calendar_id
    """, valores).fetchone()
    return {"estado": "registrada", "calendar_id": (fila or conn.execute(buscar, valores).fetchone())[0]}


def generar(conn, *, aplicar=False):
    nueva = consultar_calendario(conn)
    _iniciar(conn, aplicar=aplicar)
    if aplicar:
        conn.execute("SELECT public.prospective_lock_context()")
    with conn.cursor(row_factory=dict_row) as cursor:
        objetivo = _objetivo(cursor)
        if ((objetivo["predecessor_draw_id"], objetivo["expected_draw_id"], objetivo["target_at"])
                != (nueva.anterior, nueva.esperado, nueva.objetivo)):
            raise ErrorProspectivo("El calendario cambió. Revise el objetivo y registre una nueva verificación.")
        ahora = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        if not nueva.verificada <= ahora < nueva.vence:
            raise ErrorProspectivo("La revalidación del calendario no está vigente.")
        cursor.execute("""
            SELECT definition, first_draw_id, margin_minutes FROM public.prospective_experiments WHERE experiment_id = %s
        """, (EXPERIMENTO,))
        configuracion = cursor.fetchone()
        if (configuracion is None or configuracion["definition"] != DEFINICION
                or configuracion["margin_minutes"] != 15 or configuracion["first_draw_id"] != PRIMER_SORTEO):
            raise ErrorProspectivo("La versión instalada del experimento difiere del protocolo del código.")

        cursor.execute("""
            SELECT batch_id, last_draw_id, expected_draw_id, calendar_id, generated_at, status,
                   history_sha256, history_count, strategy, top_10
            FROM public.prospective_history
            WHERE experiment_id = %s AND target_at = %s ORDER BY strategy
        """, (EXPERIMENTO, objetivo["target_at"]))
        existentes = cursor.fetchall()
        if existentes:
            lote = existentes[0]
            if lote["status"] in ("cancelado", "sin_acreditacion", "discrepancia"):
                raise ErrorProspectivo("El lote existente está cancelado, excluido o en revisión. No se regenerará.")
            if (lote["last_draw_id"] != objetivo["predecessor_draw_id"]
                    or lote["expected_draw_id"] != objetivo["expected_draw_id"]):
                raise ErrorProspectivo("Ya existe un pronóstico inmutable con una versión distinta del objetivo.")
            return {"estado": "registrado", "objetivo": _objetivo(cursor, lote["calendar_id"]),
                    "batch_id": lote["batch_id"], "generated_at": lote["generated_at"],
                    "history_sha256": lote["history_sha256"], "history_count": lote["history_count"],
                    "rankings": {r["strategy"]: r["top_10"] for r in existentes}}

    conn.execute("SELECT public.prospective_check_conflict(%s, %s)", (EXPERIMENTO, objetivo["calendar_id"]))
    registros = conn.execute("""
        SELECT draw_id, draw_date, draw_time, winning_number FROM public.draws
        WHERE draw_id BETWEEN %s AND %s ORDER BY draw_id
    """, (PRIMER_SORTEO, objetivo["predecessor_draw_id"])).fetchall()
    historial = pd.DataFrame(registros, columns=COLUMNAS_SORTEO)
    corte = pronosticar_corte(historial, objetivo["predecessor_draw_id"])
    respuesta = {
        "estado": "dry-run", "objetivo": objetivo, "batch_id": None,
        "rankings": {p.estrategia: list(p.top_10) for p in corte.pronosticos},
        "history_sha256": corte.huella, "history_count": corte.total,
    }
    if aplicar:
        codigo = manifiesto()
        lote, fecha = conn.execute("""
            INSERT INTO public.prospective_batches (experiment_id, calendar_id, history_count, history_sha256, code_sha256,
                manifest, checked_at, checked_until, check_sha256, check_cover_sha256)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING batch_id, generated_at
        """, (EXPERIMENTO, objetivo["calendar_id"], corte.total, corte.huella, huella(codigo),
               Jsonb(codigo), nueva.verificada, nueva.vence, nueva.huella, nueva.respaldo)).fetchone()
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO public.prospective_predictions
                    (batch_id, strategy, model_version, configuration, training_count, probabilities)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, [(lote, p.estrategia, p.version, Jsonb(p.configuracion), p.muestra, list(p.probabilidades))
                  for p in corte.pronosticos])
        respuesta.update(estado="registrado", batch_id=lote, generated_at=fecha)
    return respuesta


def confirmar(conn, lote_id, *, aplicar=False):
    _iniciar(conn, aplicar=aplicar)
    if aplicar:
        conn.execute("SELECT public.prospective_lock_context()")
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM public.prospective_confirmations WHERE batch_id=%s", (lote_id,))
        existente = cur.fetchone()
        if existente:
            return existente
        cur.execute("SELECT * FROM public.prospective_batches WHERE batch_id=%s", (lote_id,))
        lote = cur.fetchone()
        if not lote:
            raise ErrorProspectivo(f"Lote {lote_id} no visible. Consulte su estado sin regenerarlo.")
        cur.execute("SELECT * FROM public.prospective_predictions WHERE batch_id=%s", (lote_id,))
        predicciones = cur.fetchall()
        datos = conn.execute("""
            SELECT draw_id,draw_date,draw_time,winning_number FROM public.draws
            WHERE draw_id BETWEEN %s AND %s ORDER BY draw_id
        """, (PRIMER_SORTEO, lote["last_draw_id"])).fetchall()
        firma = verificar_lote(datos, lote, predicciones)
        if not aplicar:
            return {"batch_id": lote_id, "content_sha256": firma, "estado": "dry-run"}
        cur.execute("""
            INSERT INTO public.prospective_confirmations (batch_id,content_sha256)
            VALUES (%s,%s) RETURNING *
        """, (lote_id, firma))
        return cur.fetchone()


def generar_confirmado(conectar, verificar):
    """Ante acuse perdido, recuperar exclusivamente el UUID ya emitido."""
    exigir_local()
    with conectar() as conn:
        salida = generar(conn, aplicar=True)
        lote = salida["batch_id"]
        try:
            conn.commit()
        except psycopg.OperationalError:
            conn.close()
    for intento in range(2):
        try:
            with verificar() as otra:
                recibo = confirmar(otra, lote, aplicar=True)
            if not recibo["timely"]:
                raise ErrorProspectivo(f"Lote {lote} excluido por confirmación fuera de plazo.")
            return dict(salida, estado="confirmado", confirmacion=recibo)
        except ErrorProspectivo as error:
            raise ErrorProspectivo(f"Lote {lote}. {error}") from None
        except psycopg.OperationalError:
            if intento:
                raise ErrorProspectivo(f"Confirmación incierta. Recupere el lote {lote} con confirmar.") from None


def tabla_disponible(conn):
    return conn.execute("SELECT to_regclass('public.prospective_history') IS NOT NULL").fetchone()[0]


def _consultar_historial(conn, *, experimento, limite):
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT prediction_id, batch_id, evaluation_id, observed_at, experiment_id, target_local, expected_draw_id, generated_at AT TIME ZONE 'UTC'
                   AS generated_utc, strategy, top_5, winner, status, hit_top_5, official_draw_id, detail, tipo
            FROM public.prospective_history
            WHERE (%s::text IS NULL OR experiment_id = %s)
            ORDER BY target_at DESC, strategy LIMIT %s
        """, (experimento, experimento, limite))
        return cursor.fetchall()


def historial(conn, *, experimento=None, limite=80):
    if limite < 1:
        raise ErrorProspectivo("El límite del historial debe ser positivo.")
    _iniciar(conn)
    return _consultar_historial(conn, experimento=experimento, limite=limite)


def _consultar_rendimiento(conn, experimento):
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT experiment_id, strategy, count(*) AS registradas,
                   count(*) FILTER (WHERE status = 'evaluado') AS evaluadas,
                   count(*) FILTER (WHERE hit_top_1) AS top_1,
                   count(*) FILTER (WHERE hit_top_3) AS top_3,
                   count(*) FILTER (WHERE hit_top_5) AS top_5,
                   count(*) FILTER (WHERE hit_top_10) AS top_10,
                   avg(log_loss) AS log_loss, avg(brier) AS brier
            FROM public.prospective_history
            WHERE (%s::text IS NULL OR experiment_id = %s)
            GROUP BY experiment_id, strategy ORDER BY experiment_id, strategy
        """, (experimento, experimento))
        filas = cursor.fetchall()
    for fila in filas:
        n = fila["evaluadas"]
        for k in TOPS:
            aciertos = fila[f"top_{k}"]
            inferior, superior = intervalo_wilson(aciertos, n) if n else (None, None)
            fila.update({
                f"tasa_top_{k}": aciertos / n if n else None,
                f"ic95_inf_top_{k}": inferior, f"ic95_sup_top_{k}": superior, f"teorico_top_{k}": k / 100,
            })
    return filas


def rendimiento(conn, *, experimento=None):
    _iniciar(conn)
    return _consultar_rendimiento(conn, experimento)


def panel(conn, *, experimento=EXPERIMENTO, limite=80, solo_agenda=False):
    _iniciar(conn)
    if not tabla_disponible(conn):
        return None, [], []
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM public.prospective_schedule")
        agenda = cur.fetchone() or {}
    if solo_agenda:
        return agenda, [], []
    return agenda, _consultar_historial(conn, experimento=experimento, limite=limite), _consultar_rendimiento(conn, experimento)
