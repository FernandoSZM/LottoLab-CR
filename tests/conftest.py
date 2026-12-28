import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
import pytest


@pytest.fixture
def postgres_temporal():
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

            yield local_connection
        except subprocess.CalledProcessError as error:
            pytest.fail(log.read_text() if log.exists() else error.stderr)
        finally:
            if (data / "postmaster.pid").exists():
                run(*pg_ctl, "-m", "fast", "-w", "stop")


@pytest.fixture(autouse=True)
def entorno_de_pruebas(monkeypatch):
    # Las pruebas operativas existentes usan clientes simulados o el clúster aislado.
    import requests
    from src import jps_client
    from src.prospective import calendar
    control = jps_client.ControlJPS()
    monkeypatch.setattr(jps_client, "acceso", control)
    monkeypatch.setattr(calendar, "acceso", control)
    def sin_red(*args, **kwargs):
        pytest.fail("Solicitud externa no simulada")
    monkeypatch.setattr(requests.sessions.Session, "send", sin_red)
    monkeypatch.setenv("LOTTO_MODE", "local")
    for key in ("LOTTO_MANUAL_SERVICE", "LOTTO_JPS_RPM", "LOTTO_LOCAL_MANUAL", "LOTTO_PUBLIC_SOURCE", "LOTTO_JPS_AUTHORIZED", "LOTTO_REFRESH_SECONDS", "LOTTO_SNAPSHOT"):
        monkeypatch.delenv(key, raising=False)
