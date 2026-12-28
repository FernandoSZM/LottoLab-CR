from importlib import import_module
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest


DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"


def test_inicio_y_explorador_usan_markov_sin_consultar_postgres(monkeypatch):
    monkeypatch.syspath_prepend(str(DASHBOARD))
    database = import_module("dashboard.services.database")
    historial = pd.DataFrame({
        "sorteo": [1, 2, 3, 4, 5],
        "fecha": pd.date_range("2025-12-27", periods=5),
        "hora": "12:44:00",
        "numero": ["00", "09", "00", "09", "00"],
    })
    monkeypatch.setattr(database, "cargar_sorteos", lambda: historial)
    monkeypatch.setattr(database, "prospectivo", lambda **kw: (None, [], []))

    app = AppTest.from_file(str(DASHBOARD / "app.py")).run()
    assert not app.exception
    assert app.get("button_group")[0].value == 5
    app.switch_page("pages/3_Laboratorio.py").run()
    app.selectbox[0].select("Predictor experimental").run()
    assert app.selectbox[1].value == "Regresión logística"
    assert app.date_input
    app.selectbox[1].select("Markov").run()
    assert not app.date_input
    app.button[0].click().run()
    assert not app.exception
    assert any("siguiente sorteo" in titulo.value for titulo in app.subheader)
    assert any("Origen 00" in mensaje.value for mensaje in app.caption)

    app.selectbox[0].select("Cadenas de Markov").run()
    assert not app.exception
    assert app.title[-1].value == "Transiciones"
    assert app.selectbox[1].value == "00"
    assert [metrica.value for metrica in app.metric[:3]] == ["3", "2", "2"]
    assert len(app.get("plotly_chart")) == 3
    app.radio[0].set_value("Probabilidades suavizadas").run()
    assert not app.exception
    assert any("intensidad" in mensaje.value for mensaje in app.caption)


def test_laboratorio_muestra_el_informe_nuevo_y_el_historico():
    app = AppTest.from_file(str(DASHBOARD / "pages" / "3_Laboratorio.py")).run()
    assert not app.exception
    assert app.selectbox[1].value == "Comparación con Markov"
    assert app.selectbox[2].value == "Prueba histórica reservada"
    assert set(app.dataframe[0].value["Modelo"]) == {
        "Uniforme", "Bayesiano", "Regresión logística", "Árboles potenciados", "Markov",
    }
    app.selectbox[2].select("Período adicional").run()
    app.radio[0].set_value(10).run()
    assert not app.exception
    assert app.metric[1].value == "992"
    app.selectbox[1].select("Comparación histórica").run()
    assert not app.exception
    assert app.metric[0].value == "4"
