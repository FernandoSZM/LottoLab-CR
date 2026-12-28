from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
from streamlit.testing.v1 import AppTest

from src.prediction import backtest_storage


DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"


def test_pagina_ejecuta_solo_al_enviar_y_conserva_historial_al_filtrar(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(DASHBOARD))
    database = import_module("dashboard.services.database")
    cargar = Mock(return_value=pd.DataFrame({
        "sorteo": range(1, 13), "fecha": pd.date_range("2025-01-01", periods=12),
        "hora": "12:55", "numero": ["00", "09"] * 6,
    }))
    monkeypatch.setattr(database, "cargar_sorteos", cargar)
    guardar = backtest_storage.guardar_backtesting
    monkeypatch.setattr(backtest_storage, "DIRECTORIO_BACKTESTING", tmp_path)
    monkeypatch.setattr(backtest_storage, "guardar_backtesting", lambda resultado: guardar(resultado, tmp_path))

    app = AppTest.from_file(str(DASHBOARD / "pages" / "5_Backtesting.py")).run()
    assert not app.exception and app.title[0].value == "Backtesting"
    cargar.assert_not_called()
    app.multiselect[0].set_value(["uniforme", "markov"])
    app.number_input[0].set_value(0)
    app.button[0].click().run()
    assert not app.exception
    assert len(list(tmp_path.glob("*/predicciones.parquet"))) == 1
    assert len(app.get("download_button")) == 1
    assert any("Cinco estimados" in tabla.value for tabla in app.dataframe)
    filtro = next(control for control in app.selectbox if control.label == "Resultado Top 5")
    filtro.select("Fallos").run()
    assert not app.exception
    tabla = next(tabla.value for tabla in app.dataframe if "Cinco estimados" in tabla.value)
    assert set(tabla["Resultado"]) == {"– Fallo"}
    assert tabla["Cinco estimados"].str.contains(" · ", regex=False).all()
    cargar.assert_called_once()
