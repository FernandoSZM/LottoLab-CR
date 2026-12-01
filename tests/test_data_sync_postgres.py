import os
import shutil
import subprocess
from datetime import date, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import psycopg
import pytest

from dashboard.services import database
from src import data_sync, db_loader


pytestmark = pytest.mark.skipif(
    os.getenv("LOTTO_TEST_LOCAL_POSTGRES") != "1",
    reason="Requiere un PostgreSQL local y desechable con LOTTO_TEST_LOCAL_POSTGRES=1.",
)
DAY = date(2025, 12, 28)
NEXT = date(2025, 12, 29)


@pytest.fixture
def connect(monkeypatch):
    for command in ("initdb", "pg_ctl"):
        if not shutil.which(command):
            pytest.fail(f"No se encontró {command} en PATH.")

    with TemporaryDirectory(prefix="ll-sync-pg-", dir="/tmp") as folder:
        data = Path(folder) / "pgdata"
        log = Path(folder) / "postgres.log"

        def run(*argv):
            return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=30)

        run("initdb", "-D", str(data), "-A", "trust", "--no-locale", "-U", "sync_test", "-E", "UTF8")
        pg_ctl = ("pg_ctl", "-D", str(data))
        try:
            options = f"-c listen_addresses='' -c logging_collector=off -c unix_socket_directories={folder}"
            run(*pg_ctl, "-l", str(log), "-o", options, "-w", "start")

            def local_connection():
                return psycopg.connect(
                    host=folder, port=5432, dbname="postgres",
                    user="sync_test", connect_timeout=5,
                )

            monkeypatch.setattr(db_loader, "connect_db", local_connection)
            monkeypatch.setattr(database, "connect_db", local_connection)
            yield local_connection
        except subprocess.CalledProcessError as error:
            pytest.fail(log.read_text() if log.exists() else error.stderr)
        finally:
            if (data / "postmaster.pid").exists():
                run(*pg_ctl, "-m", "fast", "-w", "stop")


def seed_draws(connect, *, metadata=False):
    extra_columns = """
        , mega_number VARCHAR(2),
        is_reventado BOOLEAN,
        ball_color TEXT CHECK (ball_color IS DISTINCT FROM 'rechazar en prueba'),
        prize_multiplier NUMERIC,
        draw_status INTEGER,
        valid_until DATE,
        data_source TEXT,
        synced_at TIMESTAMPTZ
    """ if metadata else ""
    with connect() as conn:
        conn.execute("""
            CREATE TABLE draws (
                draw_id INTEGER PRIMARY KEY,
                draw_date DATE NOT NULL,
                draw_time TIME NOT NULL,
                winning_number VARCHAR(2) NOT NULL,
                description TEXT
        """ + extra_columns + ")")
        conn.execute("""
            INSERT INTO draws VALUES
                (23231, '2025-12-28', '19:30:00', '09', 'Descripción del PDF')
        """)


def fake_jps(color="Roja"):
    client = Mock()
    client.historical.return_value = [
        {"dia": DAY.isoformat(), "tarde": {
            "numeroSorteo": 23231, "fecha": "2025-12-28T19:30:00",
            "numero": 9, "meganNumero": 0, "in_reventado": False,
            "colorBolita": color, "descripcionBolita": "Descripción JPS",
            "estado": "0", "vigencia": "2026-01-28T00:00:00Z",
        }},
        {"dia": NEXT.isoformat(), "manana": {
            "numeroSorteo": 23232, "fecha": "2025-12-29T12:48:23", "numero": "00",
        }},
    ]
    return client


def test_dry_run_works_on_the_original_schema(connect):
    seed_draws(connect)
    client = fake_jps()

    report = data_sync.sync(client, end=NEXT)
    assert (len(report.new), report.existing, len(report.enrichments)) == (1, 1, 1)
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM draws").fetchone() == (1,)
        assert "mega_number" not in db_loader.draw_columns(conn)

    client.reset_mock()
    with pytest.raises(data_sync.SyncError, match="06_draw_sync_metadata"):
        data_sync.sync(client, end=NEXT, apply=True)
    client.historical.assert_not_called()


def test_apply_preserves_the_pdf_result_and_is_idempotent(connect):
    seed_draws(connect, metadata=True)
    client = fake_jps()
    assert list(database.cargar_sorteos()["sorteo"]) == [23231]

    report = data_sync.sync(client, start=DAY, end=NEXT, apply=True)
    assert report.applied
    assert (len(report.new), report.existing, len(report.enrichments)) == (1, 1, 1)
    assert list(database.cargar_sorteos()["sorteo"]) == [23231, 23232]

    with connect() as conn:
        persisted = conn.execute("""
            SELECT winning_number, draw_time, description, mega_number, is_reventado,
                   data_source, draw_status, valid_until, synced_at
            FROM draws ORDER BY draw_id
        """).fetchall()
    assert persisted[0][:-1] == (
        "09", time(19, 30), "Descripción del PDF", "00", False,
        "jps_api_enrichment", 0, date(2026, 1, 28),
    )
    assert persisted[1][:-1] == ("00", time(12, 48, 23), None, None, None, "jps_api", None, None)
    assert all(row[-1] is not None for row in persisted)

    repeated = data_sync.sync(client, start=DAY, end=NEXT, apply=True)
    assert (len(repeated.new), repeated.existing, len(repeated.enrichments)) == (0, 2, 0)
    assert not repeated.discrepancies
    with connect() as conn:
        assert conn.execute("SELECT synced_at FROM draws ORDER BY draw_id").fetchall() == [
            (row[-1],) for row in persisted
        ]


def test_failed_enrichment_rolls_back_a_preceding_insert(connect):
    seed_draws(connect, metadata=True)
    client = fake_jps(color="rechazar en prueba")

    with pytest.raises(psycopg.errors.CheckViolation):
        data_sync.sync(client, start=DAY, end=NEXT, apply=True)

    with connect() as conn:
        assert conn.execute("SELECT draw_id, mega_number, synced_at FROM draws").fetchall() == [
            (23231, None, None)
        ]


@pytest.mark.parametrize(("issue", "diagnostic"), [
    ("conflict", "Discrepancias · 1"),
    ("invalid", "Inválidos · 1"),
    ("gap", "Huecos nuevos · 1 IDs"),
    ("empty", "Bloques con respuesta vacía · 1"),
])
def test_strict_cli_writes_nothing_on_quality_failure(connect, monkeypatch, capsys, issue, diagnostic):
    seed_draws(connect, metadata=True)
    client = fake_jps()
    days = client.historical.return_value
    args = ["--start-date", DAY.isoformat(), "--end-date", NEXT.isoformat(), "--apply"]
    if issue == "conflict":
        days[0]["tarde"]["numero"] = 8
    elif issue == "invalid":
        days[1]["tarde"] = {
            "numeroSorteo": 23233, "fecha": "2025-12-29T20:48:23", "numero": None,
        }
    elif issue == "gap":
        days[1]["manana"]["numeroSorteo"] = 23233
    else:
        client.historical.side_effect = [[days[0]], []]
        monkeypatch.setattr(data_sync, "sleep", lambda _: None)
        args += ["--block-days", "1"]
    monkeypatch.setattr(data_sync, "JPSClient", lambda session, **kwargs: client)

    assert data_sync.main(args) == 2

    output = capsys.readouterr().out
    assert "Sincronización bloqueada" in output
    assert diagnostic in output
    with connect() as conn:
        assert conn.execute("SELECT draw_id, mega_number, synced_at FROM draws").fetchall() == [
            (23231, None, None)
        ]


def test_apply_can_partially_fill_a_historical_gap(connect):
    seed_draws(connect, metadata=True)
    with connect() as conn:
        conn.execute("""
            INSERT INTO draws (draw_id, draw_date, draw_time, winning_number)
            VALUES (23235, '2025-12-31', '19:30:00', '08')
        """)
    client = fake_jps()
    recovered = client.historical.return_value[1]["manana"]
    recovered["numeroSorteo"] = 23233
    client.historical.return_value = [
        {"dia": NEXT.isoformat(), "especial": recovered},
        {"dia": "2025-12-30", "manana": None, "mediaTarde": [], "tarde": None},
    ]

    report = data_sync.sync(client, start=NEXT, end=date(2025, 12, 30), apply=True)

    assert report.applied
    assert report.preexisting_gaps == [(23232, 23232), (23234, 23234)]
    assert not report.new_gaps
    with connect() as conn:
        assert conn.execute("SELECT draw_id FROM draws ORDER BY draw_id").fetchall() == [
            (23231,), (23233,), (23235,),
        ]
