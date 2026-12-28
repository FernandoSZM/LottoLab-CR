import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
import requests
from streamlit.testing.v1 import AppTest

from dashboard.components.predictor import estimar
from dashboard.services import database
from src import jps_client
from src.data_validator import COSTA_RICA
from src.public_results import MINIMO, ResultadosPublicos
from src.runtime import intervalo_publico
from src.snapshot import MUESTRA, RAIZ

AHORA = datetime(2026, 12, 28, 18, 0, tzinfo=COSTA_RICA)
APP = str(RAIZ / "dashboard/app.py")


def sorteo(numero=10, hora=12, ganador=4, dia=AHORA):
    return {"numeroSorteo": numero, "fecha": dia.replace(hour=hora).isoformat(), "numero": ganador}


def respuesta(*sorteos, fecha=AHORA, status=200):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps([{"dia": fecha.date().isoformat(), "manana": sorteos}]).encode()
    return r


@pytest.fixture
def red(monkeypatch):
    monkeypatch.setenv("LOTTO_MODE", "demo")
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "jps")
    monkeypatch.setenv("LOTTO_JPS_AUTHORIZED", "1")
    monkeypatch.setattr(jps_client, "sleep", lambda _: None)
    get = Mock(return_value=respuesta(sorteo()))
    monkeypatch.setattr(requests.Session, "get", get)
    database._lector.clear()
    yield get
    database._lector.clear()


def test_cache_compartida_y_zona_horaria(red, monkeypatch):
    assert intervalo_publico() == 300
    monkeypatch.setenv("LOTTO_REFRESH_SECONDS", "90")
    lector = ResultadosPublicos(intervalo_publico())
    with ThreadPoolExecutor(max_workers=6) as pool:
        estados = list(pool.map(lector.obtener, [AHORA.astimezone(timezone.utc)] * 12))
    assert all(e is estados[0] for e in estados)
    assert red.call_count == 1 and lector.obtener(AHORA + timedelta(seconds=89)) is estados[0]
    assert red.call_args.args == (jps_client.HISTORICAL_URL,)
    params = red.call_args.kwargs
    assert params["params"] == {"fechaInicio": "2026-11-29", "fechaFin": "2026-12-28"}
    assert params["timeout"] == (3, 6) and not params["allow_redirects"]
    assert estados[0].comprobacion.tzinfo == COSTA_RICA
    assert estados[0].sorteos[0].winning_number == "04"
    monkeypatch.setenv("LOTTO_REFRESH_SECONDS", "0")
    with pytest.raises(ValueError):
        intervalo_publico()


def test_incremental_orden_solape_y_duplicados(red):
    lector = ResultadosPublicos(300)
    lector.obtener(AHORA)
    anterior = AHORA - timedelta(days=1)
    nuevo = sorteo(11, 17, 0)
    nuevo["fecha"] = "2026-12-28T23:00:00Z"
    red.side_effect = [respuesta(nuevo, sorteo(), nuevo),
                       respuesta(sorteo(9, dia=anterior), fecha=anterior)]
    estado = lector.obtener(AHORA + timedelta(minutes=5))
    assert [d.draw_id for d in estado.sorteos] == [9, 10, 11]
    assert estado.sorteos[-1].winning_number == "00" and estado.sorteos[-1].draw_time.hour == 17
    assert red.call_args_list[1].kwargs["params"] == {"fechaInicio": "2026-12-28", "fechaFin": "2026-12-28"}
    assert red.call_args_list[2].kwargs["params"]["fechaFin"] == "2026-12-27"
    assert not estado.error and not estado.error_historico and not estado.estimable


@pytest.mark.parametrize("lote", [
    [], [sorteo(10, ganador=90)], [sorteo(), sorteo(10, ganador=90)], [sorteo(), sorteo(12, 14)],
    [sorteo(11, 14)], [sorteo(), sorteo(11, 19)], [sorteo(), sorteo(11, 12)],
    [sorteo(), sorteo(11, 11)], [sorteo(), sorteo(11, 16, 100)], [sorteo(), {"numero": 7}],
    [sorteo(), sorteo(11, dia=AHORA - timedelta(days=1))],
])
def test_lotes_incompletos_o_invalidos_conservan_el_corte(red, lote):
    lector = ResultadosPublicos(300)
    previo = lector.obtener(AHORA)
    red.return_value = respuesta(*lote)
    actual = lector.obtener(AHORA + timedelta(minutes=5))
    assert actual.error and actual.desactualizado and not actual.estimable
    assert actual.sorteos == previo.sorteos and actual.exito == previo.exito
    assert actual.comprobacion > actual.exito and red.call_count == 2


def test_reintentos_limitados_cache_de_error_y_recuperacion(red):
    lector = ResultadosPublicos(300)
    previo = lector.obtener(AHORA)
    red.side_effect = [requests.Timeout(), respuesta(status=503),
                       respuesta(sorteo(), sorteo(11, 17)), respuesta(status=403)]
    error = lector.obtener(AHORA + timedelta(minutes=5))
    assert error.error and error.sorteos == previo.sorteos
    assert lector.obtener(AHORA + timedelta(minutes=9)) is error and red.call_count == 3
    recuperado = lector.obtener(AHORA + timedelta(minutes=10))
    assert not recuperado.error and recuperado.error_historico
    assert recuperado.sorteos[-1].draw_id == 11 and red.call_count == 5


def test_consulta_exitosa_puede_ser_antigua(red):
    dia = AHORA - timedelta(days=2)
    red.return_value = respuesta(sorteo(dia=dia), fecha=dia)
    estado = ResultadosPublicos(300).obtener(AHORA)
    assert not estado.error and estado.desactualizado and not estado.estimable


def test_jps_publica_bloquea_otras_url_archivo_y_fuentes(red, monkeypatch):
    hoy = AHORA.date()
    with pytest.raises(PermissionError):
        jps_client.JPSClient(requests.Session())._get_response("https://example.org/")
    with pytest.raises(PermissionError):
        jps_client.JPSClient(requests.Session(), archive=Mock()).historical(hoy, hoy)
    monkeypatch.setenv("LOTTO_SNAPSHOT", str(MUESTRA))
    with pytest.raises(PermissionError):
        database.snapshot()
    monkeypatch.delenv("LOTTO_JPS_AUTHORIZED")
    assert database.cargar_sorteos().empty
    assert database.simulacion() == ([], "")
    assert database.prospectivo() == (None, [], [])
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "synthetic")
    assert len(database.cargar_sorteos()) == 900
    with pytest.raises(PermissionError):
        ResultadosPublicos(300).obtener(AHORA)
    red.assert_not_called()


def test_inicio_sin_postgres_y_diagnostico_fuera_de_inicio(red, monkeypatch):
    for nombre in ("psycopg", "src.db_loader", "src.data_sync", "src.prospective.service"):
        monkeypatch.setitem(sys.modules, nombre, None)
    hoy = datetime.now(COSTA_RICA) - timedelta(hours=1)
    red.return_value = respuesta(sorteo(dia=hoy, hora=hoy.hour), fecha=hoy)
    app = AppTest.from_file(APP, default_timeout=10).run()
    red.assert_not_called()
    app.button[0].click().run()
    assert not app.error and not app.exception and not app.get("button_group")
    contenido = "".join(h.proto.body for h in app.get("html"))
    assert "Último resultado oficial" in contenido and "#10" in contenido and "sintéticos" not in contenido
    assert any("Última comprobación" in m.value for m in app.caption)
    assert any("suficiente historial" in m.value for m in app.caption)
    app.run()
    app.button[0].click().run()
    assert red.call_count == 3  # Dos comprobaciones, sin repetir el bloque histórico fallido.
    database._lector.clear()
    red.return_value = respuesta(status=403)
    app.button[0].click().run()
    assert not app.exception and "403" not in str(app.main)
    app.switch_page("pages/3_Laboratorio.py").run()
    app.selectbox[0].select("Calidad de datos").run()
    assert any("403" in m.value for m in app.warning)


def test_nuevo_resultado_invalida_estimacion_y_fallo_la_suspende(red, monkeypatch):
    # Lotes sintéticos de tres turnos diarios para ejercitar el cierre del historial.
    def historico(url, **kwargs):
        inicio, fin = (datetime.fromisoformat(kwargs["params"][k]) for k in ("fechaInicio", "fechaFin"))
        dias = []
        while inicio <= fin:
            base = 5000 + (inicio.date() - AHORA.date()).days * 3
            registros = [sorteo(base+i, h, (base+i) % 100, inicio) for i, h in enumerate((8, 12, 16))]
            if inicio.date() == AHORA.date() and not publicado:
                registros.pop()
            dias.append({"dia": inicio.date().isoformat(), "tarde": registros})
            inicio += timedelta(days=1)
        r = respuesta()
        r._content = json.dumps(dias).encode()
        return r

    monkeypatch.setattr("src.public_results.confirmar_publicaciones", lambda filas: datetime.now(COSTA_RICA)+timedelta(minutes=5))
    red.side_effect = historico
    monkeypatch.setenv("LOTTO_JPS_RPM", "60")
    publicado = False
    lector = ResultadosPublicos(300)
    for i in range(12):
        estado = lector.obtener(AHORA + timedelta(minutes=5*i))
    assert estado.estimable and len(estado.sorteos) >= MINIMO
    monkeypatch.setattr(database, "estado_jps", lambda: lector.estado)
    datos = database.cargar_sorteos()
    primero = estimar(datos, None, None, "Markov")
    publicado = True
    lector.obtener(AHORA + timedelta(minutes=60))
    with pytest.raises(ValueError):
        estimar(datos, None, None, "Markov")
    segundo = estimar(database.cargar_sorteos(), None, None, "Markov")
    assert segundo["sorteo_origen"] == primero["sorteo_origen"] + 1
    assert segundo["numero_origen"] != primero["numero_origen"]
    red.side_effect = requests.ConnectionError()
    lector.obtener(AHORA + timedelta(minutes=65))
    with pytest.raises(ValueError):
        estimar(database.cargar_sorteos(), None, None, "Markov")
