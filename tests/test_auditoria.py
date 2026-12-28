import os
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from src import jps_client, public_results, runtime
from src.data_validator import COSTA_RICA, Draw
from src.prospective import calendar
from src.prospective.engine import ErrorProspectivo


def test_red_cerrada_local_y_sintetico(monkeypatch):
    sesion = Mock()
    for modo in ("local", "demo"):
        monkeypatch.setenv("LOTTO_MODE", modo)
        with pytest.raises(PermissionError):
            jps_client.JPSClient(sesion).historical(datetime.now().date(), datetime.now().date())
        with pytest.raises(PermissionError):
            calendar.descargar(calendar.PORTADA, carpeta=None)
    sesion.get.assert_not_called()
    monkeypatch.setenv("LOTTO_SNAPSHOT", "archivo-ajeno")
    assert runtime.fuente_publica() == "synthetic"


def test_limite_compartido_y_bloqueo(monkeypatch):
    monkeypatch.setattr(jps_client, "jps_autorizada", lambda: True)
    monkeypatch.setenv("LOTTO_JPS_RPM", "2")
    sesion = Mock()
    sesion.get.return_value.status_code = 200
    for url in (calendar.PORTADA, jps_client.HISTORICAL_URL):
        jps_client.acceso.get(sesion, url)
    with pytest.raises(jps_client.JPSError, match="Límite"):
        jps_client.acceso.get(sesion, calendar.PAGINA)
    assert sesion.get.call_count == 2


def test_retraso_en_publicacion_impide_acreditar(monkeypatch):
    ahora = datetime.now(COSTA_RICA)
    filas = (Draw(111, ahora.date(), ahora.time(), "07"),)
    descargar = Mock(side_effect=["juego", "portada"])
    verificar = Mock(side_effect=ErrorProspectivo("Publicación atrasada"))
    monkeypatch.setattr(calendar, "descargar", descargar)
    monkeypatch.setattr(calendar, "verificar", verificar)
    with pytest.raises(ErrorProspectivo):
        public_results.confirmar_publicaciones(filas)
    verificar.assert_called_once_with(111, ahora, "07", ["juego", "portada"])
    assert all(c.kwargs["carpeta"] is None for c in descargar.call_args_list)
    estado = public_results.Estado(filas * 1000, ahora, ahora)
    assert not estado.estimable
    assert not public_results.replace(estado, vence=ahora-timedelta(seconds=1)).estimable


@pytest.mark.skipif(os.getenv("LOTTO_TEST_LOCAL_POSTGRES") != "1",
                    reason="Requiere clúster de pruebas desechable.")
def test_rol_manual_y_rollback_en_cluster_temporal(postgres_temporal):
    from pathlib import Path
    import psycopg

    sql = Path(__file__).resolve().parents[1] / "sql"
    with postgres_temporal() as db:
        db.execute("CREATE ROLE lottolab_dashboard NOLOGIN")
        db.execute("""CREATE TABLE public.draws(draw_id integer primary key, draw_date date,
                  draw_time time, winning_number varchar(2), description text)""")
        db.execute("INSERT INTO public.draws VALUES (1,'2020-01-01','12:00','01','base')")
        db.commit()
        db.execute((sql / "06_draw_sync_metadata.sql").read_text())
        db.execute((sql / "08_manual.sql").read_text())
        db.execute("SET ROLE lottolab_manual")
        func = "SELECT public.manual_record('oidc-user',%s::jsonb,'evidencia')"
        with pytest.raises(psycopg.errors.RaiseException), db.transaction():
            db.execute(func, ('{"tipo":"importacion","filas":[[2,"2020-01-02","12:00","05","https://example.org"],'
                              '[4,"2020-01-03","12:00","06","https://example.org"]]}',))
        db.execute(func, ('{"tipo":"importacion","filas":[[2,"2020-01-02","12:00","05","https://example.org"]]}',))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("DELETE FROM public.draws")
        db.execute("RESET ROLE")
        assert db.execute("SELECT count(*) FROM public.draws").fetchone() == (2,)
        assert db.execute("SELECT actor FROM public.manual_events").fetchall() == [("oidc-user",)]


def test_backtesting_y_azar_usan_postgres_por_defecto(monkeypatch):
    import sys
    from dashboard.services import database
    from scripts import analizar_azar, ejecutar_backtesting

    class LecturaConfirmada(Exception):
        pass

    leer = Mock(side_effect=LecturaConfirmada)
    monkeypatch.setattr(database, "cargar_sorteos", leer)
    monkeypatch.setattr(sys, "argv", ["prueba"])
    for herramienta in (analizar_azar, ejecutar_backtesting):
        with pytest.raises(LecturaConfirmada):
            herramienta.main()
    assert leer.call_count == 2
