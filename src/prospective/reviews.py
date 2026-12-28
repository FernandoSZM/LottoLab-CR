"""Reconciliación mediante eventos por lote. Nunca se sobrescriben los datos de draws."""
import re

from psycopg.rows import dict_row

from src.runtime import exigir_local
from src.prospective import calendar
from src.prospective.engine import ErrorProspectivo
from src.prospective.transaction import _iniciar


def _ahora(conn):
    return conn.execute("SELECT clock_timestamp()").fetchone()[0]


def _evento(conn, lote, estado, detalle, doc, vence, *, aplicar, metodo="web", ganador=None, jugado=None):
    if aplicar:
        conn.execute("""
            INSERT INTO public.prospective_evaluations
                (batch_id,previous_id,status,method,detail,source_url,evidence_sha256,
                 verified_at,valid_until,winner,played_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (lote["batch_id"], lote["evaluation_id"], estado, metodo, detalle, doc.url, doc.huella,
              doc.recuperado, vence, ganador, jugado))
    return {"lote": lote["batch_id"], "estado": estado, "detalle": detalle, "ganador": ganador}


def evaluar_pendientes(conn, *, aplicar=False, experimento=None):
    doc = calendar.descargar(calendar.PAGINA)
    web, vence = calendar.resultados(doc)
    _iniciar(conn, aplicar=aplicar)
    if aplicar:
        conn.execute("SELECT public.prospective_lock_context()")
    ahora = _ahora(conn)
    if not doc.recuperado <= ahora < vence:
        raise ErrorProspectivo("La evidencia web está fuera de vigencia.")
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT h.batch_id,h.evaluation_id,h.target_at,h.expected_draw_id,h.status,h.winner,
                   d.draw_id,d.winning_number,d.data_source,d.synced_at,
                   (d.draw_date+d.draw_time) AT TIME ZONE 'America/Costa_Rica' AS played,
                   EXISTS (SELECT FROM public.draws WHERE draw_id>h.expected_draw_id) AS later,
                   EXISTS (SELECT FROM public.draws WHERE draw_id<>h.expected_draw_id AND
                       draw_date+draw_time=h.target_at AT TIME ZONE 'America/Costa_Rica') AS ambiguous
            FROM public.prospective_history h LEFT JOIN public.draws d ON d.draw_id=h.expected_draw_id
            WHERE h.strategy='uniforme' AND h.timely AND h.method IS DISTINCT FROM 'supervisado'
              AND (%s::text IS NULL OR h.experiment_id=%s)
        """, (experimento, experimento))
        lotes = cursor.fetchall()
    salidas = []
    for fila in lotes:
        publicado = web.get(fila["expected_draw_id"])
        motivo = None
        jugado = fila["played"]
        if fila["ambiguous"] or (jugado and jugado != fila["target_at"]):
            motivo = "Horario ambiguo o modificado. Requiere revisión."
        elif not jugado and fila["later"] and ahora >= fila["target_at"]:
            motivo = "Falta el sorteo y hay resultados posteriores."
        elif publicado and jugado and publicado != (jugado, fila["winning_number"]):
            motivo = "El histórico y la página oficial discrepan."
        elif fila["status"] == "evaluado" and (fila["winner"] != fila["winning_number"]
                                               or (publicado and publicado[1] != fila["winner"])):
            motivo = "Posible corrección de un resultado ya evaluado."
        if motivo:
            if fila["status"] != "discrepancia":
                salidas.append(_evento(conn, fila, "discrepancia", motivo, doc, vence, aplicar=aplicar))
        elif fila["status"] == "evaluado":
            continue
        elif (jugado and publicado and fila["data_source"] in ("jps_api", "jps_api_enrichment")
              and fila["synced_at"] and jugado <= fila["synced_at"] <= ahora and jugado <= doc.recuperado):
            salidas.append(_evento(conn, fila, "evaluado", "Histórico y publicación web coincidentes.",
                                   doc, vence, aplicar=aplicar, ganador=publicado[1], jugado=jugado))
        else:
            salidas.append({"lote": fila["batch_id"], "estado": "pendiente",
                            "detalle": "Falta confirmar el resultado con las dos publicaciones."})
    return salidas


def revisar(conn, *, lote_id, revision, estado, motivo, fuente, evidencia, ganador=None, jugado=None,
            aplicar=False, carpeta=calendar.ARCHIVO):
    """El operador coteja el documento, incluida cualquier rectificación explícita."""
    exigir_local()
    if not calendar.FUENTE_OFICIAL.fullmatch(fuente) or len(motivo.strip()) < 8:
        raise ErrorProspectivo("Indique una fuente HTTPS oficial y un motivo detallado.")
    if estado not in ("cancelado", "discrepancia", "evaluado"):
        raise ErrorProspectivo("Estado de revisión desconocido.")
    if estado == "evaluado":
        if not re.fullmatch("[0-9]{2}", ganador or "") or not jugado or jugado.utcoffset() is None:
            raise ErrorProspectivo("Se requiere ganador de dos cifras y hora efectiva con zona.")
    elif ganador is not None or jugado is not None:
        raise ErrorProspectivo("Solo una evaluación puede incluir ganador y hora efectiva.")
    cuerpo = evidencia.read_bytes()
    if cuerpo.startswith(b"%PDF"):
        import pymupdf
        try:
            with pymupdf.open(stream=cuerpo, filetype="pdf") as pdf:
                texto = " ".join(pagina.get_text() for pagina in pdf)
        except (RuntimeError, ValueError):
            raise ErrorProspectivo("PDF de revisión ilegible.") from None
    else:
        texto = cuerpo.decode("utf-8", errors="replace")

    _iniciar(conn, aplicar=aplicar)
    if aplicar:
        conn.execute("SELECT public.prospective_lock_context()")
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT batch_id,expected_draw_id,evaluation_id,observed_at,timely
            FROM public.prospective_history WHERE batch_id=%s AND strategy='uniforme'
        """, (lote_id,))
        lote = cursor.fetchone()
    doc = calendar.Documento(fuente, cuerpo, _ahora(conn), {"modo": "revisión manual"})
    if not lote or (lote["evaluation_id"] or 0) != revision:
        raise ErrorProspectivo("No existe el lote o la revisión cambió. Consulte historial.")
    if (not re.search(r"nuevos\s*tiempos", texto, re.I)
            or not re.search(rf"(?<!\d){lote['expected_draw_id']}(?!\d)", texto)):
        raise ErrorProspectivo("La evidencia no identifica el juego y el sorteo.")
    if estado == "cancelado" and not re.search(r"cancel|suspensi|suspend|reprogram|cambio de horario", texto, re.I):
        raise ErrorProspectivo("Falta una indicación explícita de cancelación o reprogramación.")
    if estado == "evaluado" and not re.search(rf"(?<!\d)0?{int(ganador)}(?!\d)", texto):
        raise ErrorProspectivo("El ganador indicado no aparece en la evidencia.")
    if estado == "evaluado" and (not lote["timely"] or jugado > doc.recuperado
                                 or jugado <= lote["observed_at"] + calendar.MARGEN):
        raise ErrorProspectivo("La hora efectiva impide acreditar esta evaluación.")
    if aplicar:
        doc.archivar(carpeta)
    return _evento(conn, lote, estado, motivo, doc, doc.recuperado + calendar.VIGENCIA, aplicar=aplicar,
                   metodo="supervisado", ganador=ganador, jugado=jugado)
