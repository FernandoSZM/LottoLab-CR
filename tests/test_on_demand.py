import time
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from dashboard.components import predictor
from dashboard.services import database, manual
from src.snapshot import RAIZ

APP = str(RAIZ / "dashboard/app.py")
CABECERA = "sorteo,fecha,hora,numero,procedencia\n"
FILA = "100,2025-01-01,12:00:00,04,https://example.org/100\n"


class Usuario(dict):
    is_logged_in = True


@pytest.fixture
def admin(monkeypatch, tmp_path):
    monkeypatch.setenv("LOTTO_MODE", "demo")
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "manual")
    monkeypatch.setenv("LOTTO_ADMIN_SUB", "administrador")
    monkeypatch.setenv("LOTTO_ADMIN_ISSUER", "https://example.org")
    monkeypatch.setattr(manual, "RUTA", tmp_path / "historial.sqlite3")
    usuario = Usuario(iss="https://example.org", sub="administrador", exp=time.time()+3600)
    monkeypatch.setattr(manual.st, "user", usuario)
    return usuario


@pytest.mark.parametrize("cambio", [dict(sub="visitante"), dict(iss="otro"), dict(exp=0)])
def test_admin_denegado(admin, cambio):
    admin.update(cambio)
    with pytest.raises(PermissionError):
        manual.importar((CABECERA + FILA).encode())
    with pytest.raises(PermissionError):
        manual.registros(respaldo=True)
    assert not manual.RUTA.exists()


def test_importacion_acceso_respaldo_y_restauracion(admin, monkeypatch):
    assert manual.importar((CABECERA + FILA).encode()) == 1
    respaldo = manual.registros(respaldo=True).to_csv(index=False).encode()
    assert "procedencia" not in database.cargar_sorteos()
    with pytest.raises(ValueError):
        predictor.estimar(database.cargar_sorteos(), None, None, "Markov")
    monkeypatch.setattr(manual, "RUTA", manual.RUTA.with_name("restaurado.sqlite3"))
    manual.importar(respaldo)
    assert database.cargar_sorteos().numero.tolist() == ["04"]
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "synthetic")
    with pytest.raises(PermissionError):
        manual.importar(respaldo)


@pytest.mark.parametrize("campo,valor", [
    ("100,", "102,"), ("100,", "abc,"), ("2025-", "2099-"), ("12:00", "25:00"),
    ("12:00", "09:00"), (",04,", ",110,"), ("https://", "file://"), ("2025-01", "2025-13"),
    ("100,", "100,"),
])
def test_lote_manual_atomico(admin, campo, valor):
    manual.importar((CABECERA + FILA).encode())
    nueva = FILA.replace(campo, valor)
    if campo != "100,":
        nueva = nueva.replace("100,", "101,").replace("12:00", "15:00")
    with pytest.raises(ValueError):
        manual.importar((CABECERA + nueva).encode())
    assert len(manual.registros()) == 1


def test_clic_repetido_y_top_no_recalculan(monkeypatch):
    monkeypatch.setenv("LOTTO_MODE", "demo")
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "synthetic")
    predictor._estimar.clear()
    motor = Mock(wraps=predictor.generar_prediccion)
    monkeypatch.setattr(predictor, "generar_prediccion", motor)
    app = AppTest.from_file(APP, default_timeout=10).run()
    assert app.button[0].label == "Generar estimación histórica"
    motor.assert_not_called()
    app.button[0].click().run()
    app.get("button_group")[0].set_value(10).run()
    app.button[0].click().run()
    assert not app.error and not app.exception
    motor.assert_called_once()
    datos = database.cargar_sorteos()
    datos.loc[1, "numero"] = "00" if datos.loc[1, "numero"] != "00" else "01"
    predictor.estimar(datos, None, None, "Markov")
    assert motor.call_count == 2


def test_error_final_no_guarda_filas_previas(admin):
    with pytest.raises(ValueError):
        manual.importar((CABECERA + FILA + FILA.replace("100,", "102,")).encode())
    assert manual.registros().empty


def test_acreditacion_manual_expira_y_se_invalida(admin, monkeypatch):
    from datetime import datetime, timedelta
    import sqlite3
    from src.data_validator import COSTA_RICA

    fin = datetime.now(COSTA_RICA).replace(microsecond=0) - timedelta(hours=1)
    filas = "".join(f"{i},{(fin - timedelta(hours=1000-i)):%Y-%m-%d,%H:%M:%S},04,https://example.org/{i}\n"
                    for i in range(1, 1001))
    manual.importar((CABECERA + filas).encode())
    datos = database.cargar_sorteos()
    objetivo = fin + timedelta(hours=2)
    url = "https://jps.go.cr/resultados"
    for numero, hora, fuente, evidencia in [
        ("03", objetivo, url, b"test"), ("04", fin, url, b"test"),
        ("04", objetivo, "https://example.org/", b"test"), ("04", objetivo, url, b"")
    ]:
        with pytest.raises(ValueError):
            manual.acreditar(datos, 1000, numero, fin, hora, fuente, evidencia)
    manual.acreditar(datos, 1000, "04", fin, objetivo, url, b"evidencia de prueba")
    assert manual.constancia(datos)["tipo"] == "acreditacion"
    assert not manual.constancia(datos.iloc[:-1])
    with sqlite3.connect(manual.RUTA) as db:
        actor, evidencia = db.execute("SELECT actor,evidencia FROM constancias").fetchone()
        assert admin["sub"] in actor and evidencia == b"evidencia de prueba"
    class Futuro(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(minutes=6)
    monkeypatch.setattr(manual, "datetime", Futuro)
    assert not manual.constancia(datos)


def test_importacion_local_una_transaccion_sin_sqlite(admin, monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.setenv("LOTTO_MODE", "local")
    monkeypatch.setenv("LOTTO_MANUAL_SERVICE", "servicio_ficticio")
    conexion = MagicMock()
    conn = conexion.return_value.__enter__.return_value
    monkeypatch.setattr("src.db_loader.connect_db", conexion)
    conn.execute.return_value.fetchone.return_value = (False,)
    with pytest.raises(PermissionError):
        manual.importar((CABECERA + FILA).encode())
    conn.execute.return_value.fetchone.return_value = (True,)
    assert manual.importar((CABECERA + FILA).encode()) == 1
    consulta, args = conn.execute.call_args.args
    assert "public.manual_record" in consulta and admin["sub"] in args[0]
    assert args[2] == (CABECERA + FILA).encode()
    assert not manual.RUTA.exists()
