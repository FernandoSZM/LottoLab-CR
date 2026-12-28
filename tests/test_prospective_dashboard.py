from datetime import datetime
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock

from streamlit.testing.v1 import AppTest

from src.prospective import service


DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"


def test_panel_prospectivo_con_estado_vacio_y_resultados(monkeypatch):
    monkeypatch.syspath_prepend(str(DASHBOARD))
    database = import_module("dashboard.services.database")
    monkeypatch.setattr(database, "connect_db", MagicMock())
    monkeypatch.setattr(service, "panel", lambda conn: ({}, [], []))

    app = AppTest.from_file(str(DASHBOARD / "pages" / "6_Prospectivo.py")).run()
    assert not app.exception
    assert app.title[0].value == "Historial prospectivo"
    assert "Aún no hay" in app.info[-1].value
    assert not app.dataframe

    base = {"target_local": datetime(2027, 1, 6, 19, 30), "strategy": "uniforme", "top_5": list(range(5))}
    historial = [
        base | {"winner": "01", "status": "evaluado", "hit_top_5": True},
        base | {"winner": "72", "status": "evaluado", "hit_top_5": False},
        base | {"winner": None, "status": "pendiente", "hit_top_5": None},
    ]
    resumen = [{"strategy": "uniforme", "evaluadas": 2, "top_5": 1, "tasa_top_5": 0.5}]
    monkeypatch.setattr(service, "panel", lambda conn: ({"current_slot": False}, historial, resumen))
    app.run()
    assert not app.exception
    assert [m.value for m in app.metric] == ["2", "5 %"]
    assert app.dataframe[0].value["Tasa"].iloc[0] == 0.5
    assert app.dataframe[1].value["Estado"].tolist() == ["Evaluado · Acierto", "Evaluado · Fallo", "Pendiente de confirmación"]
    assert app.dataframe[1].value["Top 5"].iloc[0] == "00 · 01 · 02 · 03 · 04"

    assert "bloqueada" in app.warning[0].value
    monkeypatch.setattr(service, "panel", lambda conn: (None, [], []))
    app.run()
    assert "Migración" in app.warning[0].value
    agenda = dict(current_slot=True, expected_draw_id=42, target_local=base["target_local"],
                  valid_until=base["target_local"], special_time=True)
    monkeypatch.setattr(service, "panel", lambda conn: (agenda, [], []))
    app.run()
    assert "42" in app.success[0].value
