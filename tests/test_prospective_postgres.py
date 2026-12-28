import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Event
from time import monotonic, sleep

import numpy as np
import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.data_validator import COSTA_RICA
from src.prediction.backtest_metrics import detallar_predicciones
from src.prospective import service, calendar
from src.prospective.calendar import Constancia
from src.prospective.engine import EXPERIMENTO, PRIMER_SORTEO, ErrorProspectivo


pytestmark = pytest.mark.skipif(
    os.getenv("LOTTO_TEST_LOCAL_POSTGRES") != "1",
    reason="Requiere PostgreSQL temporal con LOTTO_TEST_LOCAL_POSTGRES=1.",
)
SQL = Path(__file__).resolve().parents[1] / "sql"
TAMANO = 1008
ULTIMO = PRIMER_SORTEO + TAMANO - 1


@pytest.fixture
def db(postgres_temporal, monkeypatch):
    with postgres_temporal() as conn:
        conn.execute("""
            CREATE TABLE draws (
                draw_id integer PRIMARY KEY, draw_date date NOT NULL, draw_time time NOT NULL,
                winning_number varchar(2) NOT NULL, description text
            )
        """)
        conn.execute((SQL / "06_draw_sync_metadata.sql").read_text())
        # Reloj controlado solo en el clúster de prueba. La instalación sin cambios se prueba aparte.
        conn.execute("""
            CREATE TABLE desplazamiento (d interval);
            INSERT INTO desplazamiento VALUES (interval '0');
            CREATE FUNCTION reloj() RETURNS timestamptz LANGUAGE sql AS
            'SELECT clock_timestamp()+d FROM public.desplazamiento'
        """)
        conn.execute((SQL / "07_prospective_predictions.sql").read_text().replace("clock_timestamp()", "public.reloj()"))
        conn.execute("""
            INSERT INTO draws (draw_id, draw_date, draw_time, winning_number, data_source, synced_at)
            SELECT i, local_at::date, local_at::time, lpad(mod(i, 100)::text, 2, '0'),
                   'jps_api', clock_timestamp()
            FROM (
                SELECT i, (clock_timestamp() AT TIME ZONE 'America/Costa_Rica')
                       - (1 + %s - i) * interval '1 minute' AS local_at
                FROM generate_series(%s::integer, %s::integer) AS gs(i)
            ) AS historial
        """, (ULTIMO, PRIMER_SORTEO, ULTIMO))
    def revalidar(anterior, instante, ganador):
        with postgres_temporal() as conn:
            fila = conn.execute("SELECT target_at FROM prospective_calendar ORDER BY calendar_id DESC LIMIT 1").fetchone()
        evento = constancia(postgres_temporal)
        return replace(evento, objetivo=fila[0]) if fila else evento

    monkeypatch.setattr(calendar, "verificar", revalidar)
    def web(url):
        import json
        from email.utils import format_datetime
        with postgres_temporal() as conn:
            filas = conn.execute("SELECT draw_id,draw_date+draw_time,winning_number FROM draws ORDER BY draw_id DESC LIMIT 4").fetchall()
        texto = "\n".join(json.dumps(dict(tipoSorteoCode="nuevostiempos", fecha=t.isoformat(),
                                          numeroSorteo=i, numero=n)) for i,t,n in filas)
        cuerpo = f"<script>self.__next_f.push({json.dumps([1,texto],separators=(',', ':'))})</script>".encode()
        fecha = ahora(postgres_temporal)
        return calendar.Documento(url, cuerpo, fecha, {"Date":format_datetime(fecha)})
    monkeypatch.setattr(calendar, "descargar", web)
    monkeypatch.setattr("src.prospective.reviews._ahora", lambda conn: ahora(postgres_temporal))
    return postgres_temporal


def ahora(db):
    with db() as conn:
        return conn.execute("SELECT public.reloj()").fetchone()[0]


def avanzar(db, minutos=31):
    with db() as conn:
        conn.execute("UPDATE desplazamiento SET d=d+%s * interval '1 minute'", (minutos,))


def constancia(db, *, demora=30):
    instante = ahora(db)
    objetivo = (instante + timedelta(minutes=demora)).astimezone(COSTA_RICA)
    return Constancia(
        objetivo, ULTIMO, ULTIMO + 1, "programado", instante - timedelta(milliseconds=10),
        instante + timedelta(minutes=4), calendar.PAGINA, "a" * 64, "c" * 64,
    )


def registrar(db, evento, aplicar=True):
    with db() as conn:
        return service.registrar_constancia(conn, evento, aplicar=aplicar)


def generar(db, aplicar=True):
    with db() as conn:
        salida = service.generar(conn, aplicar=aplicar)
    if aplicar:
        with db() as otra:
            assert service.confirmar(otra, salida["batch_id"], aplicar=True)["timely"]
    return salida


def evaluar(db, aplicar=True):
    with db() as conn:
        return service.evaluar_pendientes(conn, aplicar=aplicar)


def cuenta(db, tabla):
    from psycopg import sql

    with db() as conn:
        return conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(tabla))).fetchone()[0]


def agregar_resultado(conn, instante, numero="01", draw_id=ULTIMO + 1, fuente="jps_api"):
    local = instante.astimezone(COSTA_RICA)
    conn.execute("""
        INSERT INTO draws (draw_id, draw_date, draw_time, winning_number, data_source, synced_at)
        VALUES (%s, %s, %s, %s, %s, public.reloj())
    """, (draw_id, local.date(), local.time(), numero, fuente))


def test_migracion_reaplicable_y_vista_vacia(db):
    with db() as conn:
        conn.execute((SQL / "07_prospective_predictions.sql").read_text())
    with db() as conn:
        assert service.panel(conn) == ({}, [], [])


def test_corte_objetivo_utc_inmutable_dry_run_e_idempotencia(db):
    evento = constancia(db)
    assert registrar(db, evento, False)["estado"] == "dry-run"
    assert cuenta(db, "prospective_calendar") == 0
    version = registrar(db, evento)
    assert registrar(db, evento) == version

    with db() as conn:
        conn.execute("SET TIME ZONE 'Asia/Tokyo'")
        conn.commit()
        cita = service.inspeccionar_objetivo(conn)
    assert cita["target_local"] == evento.objetivo.replace(tzinfo=None)
    assert cita["expected_draw_id"] == ULTIMO + 1
    que_haria = generar(db, False)
    assert que_haria["estado"] == "dry-run"
    assert cuenta(db, "prospective_batches") == 0

    primera = generar(db)
    assert primera["rankings"] == que_haria["rankings"]
    assert generar(db) == primera
    renovada = replace(evento, verificada=ahora(db), huella="b" * 64)
    assert registrar(db, renovada)["calendar_id"] != version["calendar_id"]
    assert generar(db) == primera
    assert cuenta(db, "prospective_batches") == 1
    assert cuenta(db, "prospective_predictions") == 8
    with db() as conn, conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT * FROM prospective_history WHERE strategy = 'uniforme'")
        fila = cursor.fetchone()
        assert fila["tipo"] == "prospectiva"
        assert fila["status"] == "confirmado"
        assert fila["top_1"] == [0] and fila["top_3"] == [0, 1, 2]
        assert fila["top_5"] == [0, 1, 2, 3, 4]
        assert fila["top_10"] == list(range(10))
        assert fila["history_sha256"] == que_haria["history_sha256"]
        assert fila["history_count"] == TAMANO
        assert fila["generated_at"] < fila["target_at"]
        assert len(fila["code_sha256"]) == 64

    for sentencia in (
        "UPDATE prospective_predictions SET training_count = 10",
        "DELETE FROM prospective_batches",
        "TRUNCATE prospective_predictions, prospective_evaluations",
        "UPDATE prospective_experiments SET definition = definition",
    ):
        with pytest.raises(psycopg.errors.CheckViolation, match="inmutable"), db() as conn:
            conn.execute(sentencia)
    assert cuenta(db, "prospective_predictions") == 8


def test_ausencia_constancia_hueco_y_resultado_existente(db):
    with pytest.raises(psycopg.errors.CheckViolation, match="constancia"):
        generar(db)
    evento = constancia(db)
    cita = registrar(db, evento)
    with db() as conn:
        conn.execute("DELETE FROM draws WHERE draw_id = %s", (PRIMER_SORTEO + 2,))
    with pytest.raises(ErrorProspectivo, match="huecos"):
        generar(db)
    with db() as conn:
        agregar_resultado(conn, ahora(db), draw_id=ULTIMO + 1)
    with pytest.raises(psycopg.errors.CheckViolation, match="constancia"):
        generar(db)
    with pytest.raises(psycopg.errors.CheckViolation), db() as conn:
        conn.execute("""
            INSERT INTO prospective_batches
                (experiment_id, calendar_id, history_count, history_sha256, code_sha256, generated_at)
            VALUES (%s, %s, 1005, %s, %s, '2020-01-01 UTC')
        """, (EXPERIMENTO, cita["calendar_id"], "a" * 64, "b" * 64))
    assert cuenta(db, "prospective_predictions") == 0


def test_bloquea_lote_incompleto_probabilidades_invalidas_y_plazo_vencido(db):
    evento = constancia(db)
    cita = registrar(db, evento)["calendar_id"]
    insertar = """
        INSERT INTO prospective_batches (experiment_id, calendar_id, history_count, history_sha256, code_sha256,
              manifest,checked_at,checked_until,check_sha256,check_cover_sha256)
        VALUES (%s, %s, 1008, %s, %s, '{"prueba":true}',public.reloj(),public.reloj()+interval '1 minute',
                repeat('a',64),repeat('b',64)) RETURNING batch_id
    """
    params = (EXPERIMENTO, cita, "a" * 64, "b" * 64)
    with pytest.raises(psycopg.errors.CheckViolation, match="completo"), db() as conn:
        conn.execute(insertar, params)
    with db() as conn:
        for p in ([0.01] * 99, [0.02] * 100, [float("nan")] + [0.01] * 99,
                  [None] + [0.01] * 99, [-.01] + [.01] * 99, [[.01] * 100]):
            assert conn.execute("SELECT prospective_valid_probabilities(%s::float8[])", (p,)).fetchone() == (False,)
    with pytest.raises(psycopg.errors.CheckViolation, match="probabilities"), db() as conn:
        lote = conn.execute(insertar, params).fetchone()[0]
        conn.execute("""
            INSERT INTO prospective_predictions
                (batch_id, strategy, model_version, configuration, training_count, probabilities)
            VALUES (%s, 'uniforme', '1', %s, 0, %s)
        """, (lote, Jsonb({}), [.02] * 100))
    assert cuenta(db, "prospective_batches") == 0

    with pytest.raises(ErrorProspectivo, match="15 minutos"):
        registrar(db, constancia(db, demora=14))
    avanzar(db, 16)
    with pytest.raises(psycopg.errors.CheckViolation, match="constancia"), db() as conn:
        conn.execute(insertar, params)


def test_constancia_obsoleta_y_corte_anterior_a_resultado_oficial(db):
    evento = constancia(db)
    antigua = replace(evento, verificada=evento.verificada - timedelta(minutes=2), vence=evento.verificada+timedelta(minutes=1))
    registrar(db, antigua)
    with pytest.raises(psycopg.errors.CheckViolation, match="constancia"):
        generar(db, False)
    with pytest.raises(ErrorProspectivo, match="venció"):
        registrar(db, replace(antigua, vence=evento.verificada - timedelta(seconds=1)))
    assert cuenta(db, "prospective_predictions") == 0


@pytest.mark.parametrize(("numero", "acierto"), [("01", True), ("79", False)])
def test_evaluacion_oficial_metricas_aciertos_fallos_e_inmutabilidad(db, numero, acierto):
    evento = constancia(db)
    registrar(db, evento)
    lote = generar(db)
    assert {f["estado"] for f in evaluar(db)} == {"pendiente"}
    assert cuenta(db, "prospective_evaluations") == 0
    avanzar(db)
    momento = evento.objetivo
    assert momento > lote["generated_at"]
    with db() as conn:
        agregar_resultado(conn, momento, numero, fuente=None)
    assert {f["estado"] for f in evaluar(db)} == {"pendiente"}
    with db() as conn:
        conn.execute("UPDATE draws SET data_source = 'jps_api' WHERE draw_id = %s", (ULTIMO + 1,))
    assert {f["estado"] for f in evaluar(db, False)} == {"evaluado"}
    assert cuenta(db, "prospective_evaluations") == 0
    assert len(evaluar(db)) == 1
    assert evaluar(db) == []
    with db() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM prospective_history ORDER BY strategy")
        filas = cur.fetchall()
    referencia = detallar_predicciones(np.array([fila["probabilities"] for fila in filas]), [numero] * 8)
    np.testing.assert_allclose([f["log_loss"] for f in filas], referencia["log_loss"])
    np.testing.assert_allclose([f["brier"] for f in filas], referencia["brier"])
    for fila, esperado in zip(filas, referencia.itertuples()):
        assert fila["official_draw_id"] == ULTIMO + 1 and fila["winner"] == numero
        assert fila["winner_position"] == esperado.posicion_ganador
        for k in (1, 3, 5, 10):
            assert fila[f"hit_top_{k}"] == getattr(esperado, f"acierto_top_{k}")
    assert next(f for f in filas if f["strategy"] == "uniforme")["hit_top_5"] is acierto
    with db() as conn:
        resumen = service.rendimiento(conn)
    uniforme = next(f for f in resumen if f["strategy"] == "uniforme")
    assert uniforme["evaluadas"] == 1 and uniforme["tasa_top_5"] == float(acierto)
    assert uniforme["teorico_top_5"] == 0.05
    assert uniforme["ic95_inf_top_5"] <= float(acierto) <= uniforme["ic95_sup_top_5"]
    with pytest.raises(psycopg.errors.CheckViolation, match="inmutable"), db() as conn:
        conn.execute("UPDATE prospective_evaluations SET winner = '02'")


@pytest.mark.parametrize("offset", [-1, 1])
def test_rechaza_resultado_celebrado_antes_del_registro_o_con_cambio(db, offset):
    evento = constancia(db)
    registrar(db, evento)
    lote = generar(db)
    with db() as conn:
        agregar_resultado(conn, lote["generated_at"] + timedelta(microseconds=offset))
    assert {f["estado"] for f in evaluar(db)} == {"discrepancia"}
    assert cuenta(db, "prospective_evaluations") == 1
    with db() as conn:
        assert {f["status"] for f in service.historial(conn)} == {"discrepancia"}
    assert cuenta(db, "prospective_predictions") == 8


def test_objetivo_se_recupera_al_sincronizar_hora_exacta(db):
    evento = constancia(db)
    registrar(db, evento)
    generar(db)
    avanzar(db)
    with db() as conn:
        agregar_resultado(conn, ahora(db), draw_id=ULTIMO + 2)
    assert {fila["estado"] for fila in evaluar(db)} == {"discrepancia"}
    assert cuenta(db, "prospective_evaluations") == 1
    evaluar(db)
    assert cuenta(db, "prospective_evaluations") == 1
    with db() as conn:
        agregar_resultado(conn, evento.objetivo)
    assert {fila["estado"] for fila in evaluar(db)} == {"evaluado"}
    assert cuenta(db, "prospective_evaluations") == 2
    with db() as conn:
        assert {fila["status"] for fila in service.historial(conn)} == {"evaluado"}
    assert evaluar(db) == []


def revision(db, tmp_path, lote, estado, previo=0, numero=None, jugado=None):
    doc = tmp_path / "resolucion.txt"
    doc.write_text(f"Nuevos Tiempos {ULTIMO+1} {estado} {numero} {jugado}")
    with db() as conn:
        return service.revisar(conn, lote_id=lote, estado=estado, revision=previo, motivo="Resolución oficial comprobada",
                               fuente=calendar.PAGINA, evidencia=doc, ganador=numero, jugado=jugado,
                               carpeta=tmp_path, aplicar=True)


def test_cancelacion_certificada_y_siguiente_objetivo_mismo_predecesor(db, tmp_path):
    evento = constancia(db)
    registrar(db, evento)
    original = generar(db)["batch_id"]
    reemplazo = constancia(db, demora=45)
    registrar(db, reemplazo)
    with pytest.raises(psycopg.errors.CheckViolation, match="cancelación certificada"):
        generar(db)
    revision(db, tmp_path, original, "cancelado")
    assert evaluar(db) == []
    nuevo = constancia(db, demora=45)
    registrar(db, nuevo)
    assert generar(db)["batch_id"] != original
    with db() as conn:
        historial = service.historial(conn)
    assert {fila["status"] for fila in historial} == {"cancelado", "confirmado"}


def test_concurrencia_dos_generadores_un_solo_lote(db):
    registrar(db, constancia(db))
    barrera = Barrier(2, timeout=5)

    def competir():
        barrera.wait()
        return generar(db)["batch_id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        primero, segundo = [pool.submit(competir) for _ in range(2)]
        assert primero.result(timeout=10) == segundo.result(timeout=10)
    assert cuenta(db, "prospective_predictions") == 8


def test_carrera_con_sincronizacion_usa_resultado_ya_confirmado(db):
    registrar(db, constancia(db))
    iniciado = Event()

    def producir():
        iniciado.set()
        return generar(db)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with db() as sync:
            agregar_resultado(sync, ahora(db))
            tarea = pool.submit(producir)
            assert iniciado.wait(timeout=5)
            with db() as monitor:
                fin = monotonic() + 3
                bloqueada = False
                while not bloqueada and monotonic() < fin:
                    bloqueada = monitor.execute("""
                        SELECT EXISTS (
                            SELECT 1 FROM pg_locks WHERE relation = 'draws'::regclass
                                AND mode = 'ShareLock' AND NOT granted
                        )
                    """).fetchone()[0]
                    if not bloqueada:
                        sleep(.01)
                assert bloqueada
        with pytest.raises(psycopg.errors.CheckViolation):
            tarea.result(timeout=10)
    assert cuenta(db, "prospective_predictions") == 0


def test_escritor_prospectivo_puede_operar_con_solo_lectura_de_draws(db):
    registrar(db, constancia(db))
    with db() as conn:
        conn.execute("""
            CREATE ROLE prospective_writer NOLOGIN;
            GRANT USAGE ON SCHEMA public TO prospective_writer;
            GRANT SELECT ON draws, prospective_history, prospective_calendar, prospective_experiments,
                prospective_batches, prospective_predictions, prospective_evaluations TO prospective_writer;
            GRANT INSERT ON prospective_batches, prospective_predictions, prospective_evaluations TO prospective_writer;
            GRANT SELECT ON prospective_confirmations, desplazamiento TO prospective_writer;
            GRANT EXECUTE ON FUNCTION prospective_lock_context(),prospective_next(),prospective_check_conflict(text,bigint),
                prospective_valid_probabilities(float8[]),prospective_rank(float8[]) TO prospective_writer;
        """)
        conn.commit()
        conn.execute("SET ROLE prospective_writer")
        conn.commit()
        assert service.generar(conn, aplicar=True)["estado"] == "registrado"
    with db() as conn:
        assert conn.execute("SELECT count(*) FROM prospective_predictions").fetchone() == (8,)


def test_confirmacion_tardia_no_puntua_y_no_se_regenera(db):
    registrar(db, constancia(db))
    with db() as conn:
        lote = service.generar(conn, aplicar=True)["batch_id"]
        with pytest.raises(psycopg.errors.CheckViolation, match="otra conexión"):
            with conn.transaction():
                conn.execute("INSERT INTO prospective_confirmations(batch_id,content_sha256) VALUES (%s,repeat('a',64))",
                             (lote,))
    avanzar(db, 16)
    with db() as conn:
        recibo = service.confirmar(conn, lote, aplicar=True)
        assert not recibo["timely"]
    with db() as conn:
        assert service.confirmar(conn, lote, aplicar=True) == recibo
    with db() as conn:
        assert {r["status"] for r in service.historial(conn)} == {"sin_acreditacion"}
    with db() as conn:
        assert all(r["evaluadas"] == 0 for r in service.rendimiento(conn))
    assert cuenta(db, "prospective_batches") == 1


@pytest.mark.parametrize("confirmado", [False, True])
def test_desconexion_en_commit_recupera_solo_el_uuid(db, confirmado):
    registrar(db, constancia(db))

    def conexion_interrumpida():
        conn = db()
        commit = conn.commit

        def desconectar():
            if confirmado:
                commit()
            conn.close()
            raise psycopg.OperationalError("acuse perdido")

        conn.commit = desconectar
        return conn

    if confirmado:
        salida = service.generar_confirmado(conexion_interrumpida, db)
        assert salida["confirmacion"]["timely"]
        assert service.generar_confirmado(db, db)["batch_id"] == salida["batch_id"]
    else:
        with pytest.raises(ErrorProspectivo, match="no visible"):
            service.generar_confirmado(conexion_interrumpida, db)
    assert cuenta(db, "prospective_batches") == int(confirmado)
    assert cuenta(db, "prospective_confirmations") == int(confirmado)


def test_rectificacion_y_duplicidad_logica(db, tmp_path):
    primera = constancia(db)
    registrar(db, primera)
    original = generar(db)["batch_id"]
    revision(db, tmp_path, original, "cancelado")
    otra = constancia(db, demora=45)
    registrar(db, otra)
    reemplazo = generar(db)["batch_id"]
    avanzar(db, 47)
    with db() as conn:
        agregar_resultado(conn, otra.objetivo)
    assert evaluar(db)[0]["estado"] == "evaluado"
    with db() as conn:
        ids = dict(conn.execute("SELECT batch_id,evaluation_id FROM prospective_evaluations").fetchall())
    with pytest.raises(psycopg.errors.CheckViolation, match="otro lote"):
        revision(db, tmp_path, original, "evaluado", ids[original], "01", otra.objetivo)
    revision(db, tmp_path, reemplazo, "evaluado", ids[reemplazo], "09", otra.objetivo)
    with db() as conn:
        assert conn.execute("SELECT winner FROM prospective_evaluations WHERE batch_id=%s ORDER BY evaluation_id",
                            (reemplazo,)).fetchall() == [("01",), ("09",)]
        assert conn.execute("SELECT count(*) FROM prospective_history WHERE winner='09'").fetchone()[0] == 8
    with db() as conn:
        assert all(r["evaluadas"] == 1 for r in service.rendimiento(conn))
    with pytest.raises(ErrorProspectivo, match="revisión cambió"):
        revision(db, tmp_path, reemplazo, "cancelado", ids[reemplazo])


def test_cancelacion_rectificada_por_resultado_tardio(db, tmp_path):
    cita = constancia(db)
    registrar(db, cita)
    lote = generar(db)["batch_id"]
    revision(db, tmp_path, lote, "cancelado")
    avanzar(db, 35)
    with db() as conn:
        anterior = conn.execute("SELECT evaluation_id FROM prospective_evaluations").fetchone()[0]
    revision(db, tmp_path, lote, "evaluado", anterior, "00", cita.objetivo)
    with db() as conn:
        assert {f["status"] for f in service.historial(conn)} == {"evaluado"}
    assert cuenta(db, "prospective_evaluations") == 2


def test_resultado_no_corrobora_o_contradice(db, monkeypatch):
    cita = constancia(db)
    registrar(db, cita)
    generar(db)
    avanzar(db)
    with db() as conn:
        agregar_resultado(conn, cita.objetivo)
        conn.execute("UPDATE draws SET draw_status=3 WHERE draw_id=%s", (ULTIMO+1,))
    monkeypatch.setattr(calendar, "resultados", lambda doc: ({}, doc.caducidad()))
    assert evaluar(db)[0]["estado"] == "pendiente"
    assert cuenta(db, "prospective_evaluations") == 0
    monkeypatch.setattr(calendar, "resultados", lambda doc: (
        {ULTIMO+1: (cita.objetivo, "99")}, doc.caducidad()))
    assert evaluar(db)[0]["estado"] == "discrepancia"


def test_cambio_en_revalidacion_bloquea(db, monkeypatch):
    registrar(db, constancia(db))
    monkeypatch.setattr(calendar, "verificar", lambda *_: constancia(db, demora=33))
    with pytest.raises(ErrorProspectivo, match="calendario cambió"):
        generar(db)
    assert cuenta(db, "prospective_batches") == 0


def test_verificador_rechaza_historial_modificado(db):
    registrar(db, constancia(db))
    with db() as conn:
        lote = service.generar(conn, aplicar=True)["batch_id"]
    with db() as conn:
        conn.execute("UPDATE draws SET winning_number='00' WHERE draw_id=%s", (ULTIMO,))
    with pytest.raises(ErrorProspectivo, match="huella"), db() as conn:
        service.confirmar(conn, lote, aplicar=True)
    assert cuenta(db, "prospective_confirmations") == 0


def test_instalacion_y_permisos_reales_en_cluster_aislado(postgres_temporal, monkeypatch, tmp_path):
    import subprocess
    from src import db_loader

    with postgres_temporal() as conn:
        socket = conn.info.host
        conn.execute("CREATE FUNCTION reloj() RETURNS timestamptz LANGUAGE sql AS 'SELECT clock_timestamp()'")
        conn.execute("""CREATE TABLE draws (draw_id integer PRIMARY KEY,draw_date date NOT NULL,
            draw_time time NOT NULL,winning_number varchar(2) NOT NULL,description text)""")
        conn.execute((SQL / "06_draw_sync_metadata.sql").read_text())
        conn.execute("""
            INSERT INTO draws (draw_id,draw_date,draw_time,winning_number,data_source,synced_at)
            SELECT i,t::date,t::time,'07','jps_api',clock_timestamp()
            FROM (SELECT i,(clock_timestamp() AT TIME ZONE 'America/Costa_Rica')-(1+%s-i)*interval '1 minute' t
                FROM generate_series(%s::int,%s::int) i) q
        """, (ULTIMO, PRIMER_SORTEO, ULTIMO))
    subprocess.run(["psql", "-X", "-h", socket, "-p", "5432", "-U", "sync_test", "-d", "postgres",
                    "-f", str(SQL / "07_install.sql")], check=True, timeout=15)

    def entrar(rol):
        from psycopg import sql
        conn = postgres_temporal()
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier("lottolab_"+rol)))
        conn.commit()
        return conn

    cita = constancia(postgres_temporal)
    monkeypatch.setattr(calendar, "verificar", lambda *_: replace(cita, verificada=ahora(postgres_temporal)))
    with entrar("sync") as conn:
        db_loader.lock_draws_for_sync(conn)
    with entrar("calendar") as conn:
        service.registrar_constancia(conn, cita, aplicar=True)
    salida = service.generar_confirmado(lambda: entrar("generator"), lambda: entrar("verifier"))
    assert salida["confirmacion"]["timely"]
    with entrar("dashboard") as conn:
        agenda, filas, _ = service.panel(conn)
        assert agenda["current_slot"] and len(filas) == 8
    with entrar("evaluator") as conn:
        conn.execute("SELECT public.prospective_lock_context()")
        conn.execute("""INSERT INTO prospective_evaluations(batch_id,status,method,detail,source_url,
                        evidence_sha256,verified_at,valid_until) VALUES
                        (%s,'cancelado','supervisado','Prueba aislada',%s,repeat('c',64),
                          clock_timestamp(),clock_timestamp()+interval '1 minute')""", (salida["batch_id"],calendar.PAGINA))
    for rol, sentencia in [
        ("dashboard","SELECT public.prospective_lock_context()"),
        ("generator","INSERT INTO prospective_confirmations DEFAULT VALUES"),
        ("verifier","INSERT INTO prospective_predictions DEFAULT VALUES"),
        ("evaluator","INSERT INTO prospective_calendar DEFAULT VALUES"),
        ("sync","UPDATE draws SET winning_number='12'"),
        ("calendar","INSERT INTO prospective_batches DEFAULT VALUES"),
    ]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), entrar(rol) as conn:
            conn.execute(sentencia)
    with postgres_temporal() as conn:
        assert conn.execute("""SELECT count(*) FROM pg_class WHERE relname LIKE 'prospective_%'
            AND relowner <> 'lottolab_owner'::regrole""").fetchone()[0] == 0

    from scripts.predicciones_prospectivas import conexion_operativa, main
    with postgres_temporal() as conn:
        conn.execute((SQL / "07_logins.sql").read_text())
    archivo = tmp_path / "servicios"
    roles = ("generator", "verifier", "calendar", "dashboard", "sync", "evaluator")
    archivo.write_text("".join(f"[{r}]\nhost={socket}\nport=5432\nuser=piloto_{r}\ndbname=postgres\n"
                               for r in roles))
    monkeypatch.setenv("PGSERVICEFILE", str(archivo))
    with conexion_operativa("generator", "generator") as conn:
        assert conn.execute("SHOW transaction_timeout").fetchone()[0] == "1min"
    with pytest.raises(ErrorProspectivo, match="exclusiva"), conexion_operativa("verifier", "generator"):
        pytest.fail("Un generador no puede acreditar su propio lote")
    # El flujo de la CLI usa los servicios de libpq y la migración sin modificar.
    with postgres_temporal() as conn:
        conn.execute("""INSERT INTO draws (draw_id,draw_date,draw_time,winning_number,data_source,synced_at)
            SELECT %s,t::date,t::time,'23','jps_api',clock_timestamp()
            FROM (SELECT clock_timestamp() AT TIME ZONE 'America/Costa_Rica' AS t) q""", (ULTIMO+1,))
    siguiente = replace(constancia(postgres_temporal, demora=70), anterior=ULTIMO+1, esperado=ULTIMO+2)
    monkeypatch.setattr(calendar, "verificar", lambda *_: replace(siguiente, verificada=ahora(postgres_temporal)))
    monkeypatch.setenv("LOTTO_DB_SERVICE", "calendar")
    assert main(["registrar-calendario", "--apply"]) == 0
    monkeypatch.setenv("LOTTO_DB_SERVICE", "generator")
    monkeypatch.setenv("LOTTO_VERIFIER_SERVICE", "verifier")
    assert main(["proximo"]) == 0
    assert main(["generar", "--dry-run"]) == 0
    assert main(["generar", "--apply"]) == 0
    assert main(["generar", "--apply"]) == 0
    assert cuenta(postgres_temporal, "prospective_confirmations") == 2
    monkeypatch.setenv("LOTTO_DB_SERVICE", "dashboard")
    assert main(["historial"]) == 0
    assert main(["rendimiento"]) == 0
