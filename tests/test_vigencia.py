from datetime import datetime, timedelta
from unittest.mock import MagicMock, Mock

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from dashboard.components import predictor
from dashboard.services import database, manual
from src.data_validator import COSTA_RICA
from src.jps_client import JPSClient, JPSError
from src.snapshot import RAIZ


def historial(fin):
    return pd.DataFrame({
        "sorteo": range(23287, 24287),
        "fecha": pd.date_range(end=fin.date(), periods=1000),
        "hora": str(fin.time()), "numero": "99",
    })


def iniciar():
    return AppTest.from_file(str(RAIZ / "dashboard/app.py"), default_timeout=10).run()


def tiene_ranking(app):
    assert not app.exception and not app.error
    return any('class="ll-ranking"' in h.proto.body for h in app.get("html"))


def test_corte_del_21_sin_autorizacion(monkeypatch):
    datos = historial(datetime(2026, 12, 21, 19, 30))
    monkeypatch.setattr(database, "cargar_sorteos", lambda: datos)
    monkeypatch.setattr(database, "prospectivo", lambda **kw: (None, [], []))
    motor = Mock()
    monkeypatch.setattr(predictor, "generar_prediccion", motor)
    app = iniciar()
    app.button[0].click().run()
    assert not tiene_ranking(app)
    assert "bloqueada" in app.info[0].value
    motor.assert_not_called()


@pytest.mark.parametrize("modo", ["local", "demo"])
def test_verifica_cada_clic_y_descarta_el_ranking_anterior(monkeypatch, modo):
    monkeypatch.setenv("LOTTO_MODE", modo)
    monkeypatch.setenv("LOTTO_PUBLIC_SOURCE", "jps")
    monkeypatch.setenv("LOTTO_JPS_AUTHORIZED", "1")
    database._lector.clear()
    fin = (datetime.now(COSTA_RICA) - timedelta(hours=2)).replace(microsecond=0)
    datos = historial(fin)
    monkeypatch.setattr(database, "prospectivo", lambda **kw: (None, [], []))
    if modo == "local":
        monkeypatch.setattr(database, "cargar_sorteos", lambda: datos)
    else:
        database._lector(300).estado = database.lector_local(datos).estado

    def lote(n):
        dias = {}
        for i in range(n):
            hora = fin + timedelta(minutes=i)
            fecha = hora.date().isoformat()
            dias.setdefault(fecha, {"dia": fecha, "tarde": []})["tarde"].append(
                {"numeroSorteo": 24286+i, "fecha": hora.isoformat(), "numero": 99-i})
        return list(dias.values())

    monkeypatch.setattr("src.public_results.confirmar_publicaciones", lambda filas: datetime.now(COSTA_RICA)+timedelta(minutes=5))
    api = Mock(side_effect=[lote(1), lote(2), JPSError("sin conexión")])
    monkeypatch.setattr(JPSClient, "historical", api)
    app = iniciar()
    api.assert_not_called()
    app.button[0].click().run()
    assert tiene_ranking(app)
    app.get("button_group")[0].set_value(3).run()
    assert api.call_count == 1
    app.button[0].click().run()
    if modo == "local":
        assert not tiene_ranking(app)
        assert any("bloqueada" in m.value for m in app.info)
    else:
        assert any("#24287" in m.value for m in app.caption)
    assert api.call_count == 2
    app.button[0].click().run()
    assert api.call_count == 3 and not tiene_ranking(app)
    assert "ranking_inicio" not in app.session_state
    assert datos.iloc[-1].sorteo == 24286


def test_incompleto_y_complemento_manual(monkeypatch, tmp_path):
    base = historial(datetime(2026, 12, 21, 19, 30))
    with pytest.raises(ValueError):
        database.lector_local(base.drop(index=998))
    monkeypatch.setenv("LOTTO_LOCAL_MANUAL", "1")
    monkeypatch.setattr(manual, "RUTA", tmp_path / "manual.sqlite3")
    monkeypatch.setattr(database, "connect_db", MagicMock())
    monkeypatch.setattr(database, "_leer_sql", lambda conn: base)
    csv = b"sorteo,fecha,hora,numero,procedencia\n24287,2026-12-22,12:00:00,08,https://example.org/resultado\n"
    with pytest.raises(PermissionError):
        manual.importar(csv.replace(b"24287", b"24288"))
    with pytest.raises(PermissionError):
        manual.importar(csv)
    assert not manual.RUTA.exists()
    assert database.cargar_sorteos().equals(base)
