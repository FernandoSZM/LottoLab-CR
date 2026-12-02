from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from dashboard.components import randomness
from src.analysis.randomness import ConfiguracionAzar, analizar_azar
from src.analysis.randomness_storage import guardar_azar


def test_laboratorio_abre_una_corrida_local_y_muestra_graficos(monkeypatch, tmp_path):
    datos = pd.DataFrame({
        "sorteo": np.arange(1, 251), "fecha": pd.date_range("2025-01-01", periods=250),
        "hora": "12:55", "numero": np.random.default_rng(25).integers(0, 100, 250),
    })
    guardar_azar(analizar_azar(datos, ConfiguracionAzar(permutaciones=9)), tmp_path)
    monkeypatch.setattr(randomness, "DIRECTORIO_AZAR", tmp_path)
    ruta = Path(__file__).resolve().parents[1] / "dashboard" / "pages" / "3_Laboratorio.py"
    app = AppTest.from_file(str(ruta)).run()
    app.get("button_group")[0].set_value("Patrones del historial").run()
    assert not app.exception
    assert "p Holm" in app.dataframe[0].value
    assert app.get("download_button")
    for vista in ("Orden y entropía", "Transiciones", "Cambios y periodicidad"):
        app.radio[0].set_value(vista).run()
        assert not app.exception
        assert app.get("plotly_chart")
    for detalle in ("Ventanas móviles", "Espectro"):
        app.radio[1].set_value(detalle).run()
        assert not app.exception
        assert app.get("plotly_chart")
