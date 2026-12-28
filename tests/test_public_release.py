import json
from datetime import datetime, time
from unittest.mock import MagicMock, Mock

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from dashboard.components.predictor import estimar
from dashboard.services import database
from scripts.exportar_snapshot import muestra
from src import data_sync, db_loader
from src.analysis.randomness_storage import guardar_azar
from src.jps_client import JPSClient
from src.prediction.backtest_storage import guardar_backtesting
from src.prediction.backtesting import simular_backtesting
from src.prospective import calendar, service
from src.runtime import modo
from src.snapshot import MUESTRA, RAIZ, exportar, leer_snapshot

APP = str(RAIZ / "dashboard/app.py")


def iniciar():
    return AppTest.from_file(APP, default_timeout=12).run()


def html(app):
    return "".join(elemento.proto.body for elemento in app.get("html"))


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv("LOTTO_MODE", "demo")
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "synthetic")
    for clave in ("LOTTO_SNAPSHOT", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "LOTTO_DB_SERVICE"):
        monkeypatch.delenv(clave, raising=False)
    def prohibido(*args, **kwargs):
        pytest.fail("La demo intentó acceder a recursos operativos.")
    monkeypatch.setattr(db_loader, "load_dotenv", prohibido)
    monkeypatch.setattr(db_loader.psycopg, "connect", prohibido)
    monkeypatch.setattr(service, "panel", prohibido)
    monkeypatch.setattr(calendar.requests.Session, "get", prohibido)


def test_demo_sin_credenciales_ni_servicios(demo, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    app = iniciar()
    assert not app.exception and not app.error
    assert "Datos sintéticos" in html(app) and "Último resultado" in html(app)
    assert not app.success and not app.date_input
    assert "ll-ranking" not in html(app).split("<style>")[0]
    app.button[0].click().run()
    for k in (3, 10, 5):
        app.get("button_group")[0].set_value(k).run()
        assert html(app).count("<small>#") == k
    app.switch_page("pages/3_Laboratorio.py").run()
    assert len(app.selectbox[0].options) == 7
    assert "Comparación de modelos" not in app.selectbox[0].options
    for herramienta in app.selectbox[0].options:
        app.selectbox[0].select(herramienta).run()
        assert not app.exception and not app.error
        if herramienta == "Backtesting":
            assert not app.button and app.dataframe
        if herramienta == "Predictor experimental":
            assert "Regresión logística" not in app.selectbox[1].options
    assert not list(tmp_path.iterdir())


def test_separacion_de_resultados_y_estados_vacios(demo):
    app = iniciar().switch_page("pages/historial.py").run()
    assert "Aún no hay predicciones" in html(app) and not app.dataframe
    app.switch_page("pages/rendimiento.py").run()
    assert "Simulación histórica" in app.subheader[0].value
    assert app.metric[0].value == "400"
    assert sum(int(m.value) for m in app.metric[1:3]) == 400
    assert app.get("plotly_chart")
    app.get("button_group")[0].set_value("Prospectivo real").run()
    assert not app.metric and not app.get("plotly_chart")
    assert "Aún no hay predicciones evaluadas" in html(app)


def test_bloqueo_interno_antes_de_efectos(demo, tmp_path):
    cliente = Mock()
    for operacion in (
        database.connect_db, db_loader.connect_db, lambda: data_sync.sync(cliente, apply=True),
        lambda: db_loader.write_synced_draws(cliente, [], []),
        lambda: JPSClient(cliente)._get_response("https://example.org"),
        lambda: service.generar(cliente, aplicar=True),
        lambda: service.generar_confirmado(cliente, cliente),
        lambda: calendar.descargar(calendar.PAGINA, carpeta=tmp_path),
        lambda: guardar_azar(None, tmp_path), lambda: guardar_backtesting(None, tmp_path),
        lambda: simular_backtesting(None), lambda: estimar(None, None, None, "Regresión logística"),
        lambda: exportar(None, tmp_path / "archivo", procedencia="prueba"),
    ):
        with pytest.raises(PermissionError):
            operacion()
    assert not cliente.mock_calls and not list(tmp_path.iterdir())


def test_modo_por_defecto_y_desconocido(demo, monkeypatch):
    monkeypatch.delenv("LOTTO_MODE")
    assert modo() == "demo"
    monkeypatch.setenv("LOTTO_MODE", "desconocido")
    assert "LOTTO_MODE" in iniciar().error[0].value
    with pytest.raises(ValueError):
        db_loader.connect_db()


@pytest.mark.parametrize("contenido", [None, b"{}", b"corrupto", MUESTRA.read_bytes().replace(b'"cantidad": 900', b'"cantidad": 901')])
def test_snapshot_ausente_invalido_o_alterado(demo, monkeypatch, tmp_path, contenido):
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "snapshot")
    ruta = tmp_path / "privado.json"
    if contenido:
        ruta.write_bytes(contenido)
    monkeypatch.setenv("LOTTO_SNAPSHOT", str(ruta))
    app = iniciar()
    assert app.error and "privado" not in app.error[0].value and not app.exception
    assert not app.metric


def test_exportacion_reproducible_y_depurada(tmp_path):
    datos = muestra().assign(descripcion="campo que se debe omitir")
    destino = tmp_path / "muestra.json"
    exportar(datos, destino, procedencia="Muestra sintética de LottoLab CR · semilla 20261228", sintetico=True)
    assert destino.read_bytes() == MUESTRA.read_bytes()
    assert "omitir" not in destino.read_text()
    tabla, meta = leer_snapshot(destino.read_bytes())
    assert len(tabla) == meta["cantidad"] == 900 and meta["sintetico"]
    assert meta["corte"] == "2025-06-18 12:00:00"
    assert len(json.loads(destino.read_text())["sha256"]) == 64
    for invalido in (datos.iloc[:0], datos.assign(numero="999"), datos.assign(sorteo=1)):
        with pytest.raises(ValueError):
            exportar(invalido, tmp_path / "invalido", procedencia="prueba")


def test_fuentes_coinciden_y_navegacion_local(monkeypatch, tmp_path):
    datos = muestra().head(20)
    ruta = tmp_path / "prueba.json"
    exportar(datos, ruta, procedencia="prueba", sintetico=True)
    conexion = MagicMock()
    conexion.execute.return_value.fetchone.return_value = (20, 20)
    conexion.execute.return_value.fetchall.return_value = [
        (s, f.date(), time(12), f"{n:02d}") for s, f, _, n in datos.itertuples(index=False, name=None)]
    monkeypatch.setattr(database, "connect_db", MagicMock(return_value=conexion))
    conexion.__enter__.return_value = conexion
    monkeypatch.setattr(service, "panel", lambda conn, **kw: ({"current_slot": False}, [], []))
    local = database.cargar_sorteos()
    assert conexion.read_only
    app = iniciar()
    assert not app.success and not app.error
    for pagina in ("historial", "rendimiento", "3_Laboratorio"):
        app.switch_page(f"pages/{pagina}.py").run()
        assert not app.exception and not app.error
    monkeypatch.setenv("LOTTO_MODE", "demo")
    monkeypatch.setenv("LOTTO_SNAPSHOT", str(ruta))
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "snapshot")
    demo = database.cargar_sorteos()
    pd.testing.assert_frame_equal(local, demo, check_dtype=False)
    for modelo in ("Markov", "Bayesiano"):
        args = (None, None) if modelo == "Markov" else ("2024-01-01", "12:00")
        np.testing.assert_array_equal(estimar(local, *args, modelo)["probabilidades"],
                                      estimar(demo, *args, modelo)["probabilidades"])


def test_historial_y_rendimiento_solo_evaluadas(monkeypatch):
    fecha = datetime(2026, 10, 1, 12)
    agenda = {"current_slot": True, "expected_draw_id": 901, "target_local": fecha}
    filas = [dict(expected_draw_id=i, target_local=fecha, strategy="markov", status="evaluado",
                  winner="01", top_5=list(range(5)), hit_top_5=True) for i in range(1, 22)]
    filas.append(dict(filas[0], status="confirmado", winner=None, hit_top_5=None))
    monkeypatch.setattr(database, "prospectivo", lambda **kw: (agenda, filas, []))
    monkeypatch.setattr(database, "cargar_sorteos", muestra)
    app = iniciar()
    assert "901" in app.success[0].value
    app.switch_page("pages/historial.py").run()
    assert len(app.dataframe[0].value) == 20
    app.selectbox[2].select(2).run()
    assert len(app.dataframe[0].value) == 2
    app.selectbox[0].select("Confirmado · espera resultado").run()
    assert len(app.dataframe[0].value) == 1
    app.switch_page("pages/rendimiento.py").run()
    app.get("button_group")[0].set_value("Prospectivo real").run()
    assert [m.value for m in app.metric[:3]] == ["21", "21", "0"]


def test_arranque_sin_driver_sql_desde_otro_directorio(tmp_path):
    import subprocess
    import sys

    codigo = """
import sys
from streamlit.testing.v1 import AppTest
for nombre in ('psycopg', 'dotenv', 'src.db_loader', 'src.data_sync', 'src.prospective.service'):
    sys.modules[nombre] = None
app = AppTest.from_file(sys.argv[1], default_timeout=15).run()
assert not app.error and not app.exception and app.metric[0].value == '900'
for pagina in ('historial', 'rendimiento', '3_Laboratorio'):
    app.switch_page('pages/' + pagina + '.py').run()
    assert not app.error and not app.exception
for opcion in app.selectbox[0].options:
    app.selectbox[0].select(opcion).run()
    assert not app.error and not app.exception
"""
    subprocess.run([sys.executable, "-I", "-c", codigo, APP], check=True, timeout=45,
                   cwd=tmp_path, env={"LOTTO_MODE": "demo", "LOTTO_PUBLIC_SOURCE": "synthetic", "HOME": str(tmp_path)})


def test_error_local_no_revela_datos(monkeypatch):
    monkeypatch.setattr(database, "connect_db", Mock(side_effect=RuntimeError("dato-privado-de-prueba")))
    app = iniciar()
    assert app.error and not app.exception and "dato-privado-de-prueba" not in app.error[0].value
    app.switch_page("pages/historial.py").run()
    assert app.error and not app.exception and "dato-privado-de-prueba" not in app.error[0].value
