from src.runtime import exigir_local


def _iniciar(conn, *, aplicar=False):
    # Cada servicio recibe una conexión nueva y opera en la transacción del llamador.
    exigir_local()
    if aplicar:
        conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        conn.execute("SET LOCAL transaction_timeout = '60s'")
        conn.execute("SET LOCAL idle_in_transaction_session_timeout = '15s'")
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("SET LOCAL statement_timeout = '30s'")
    else:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    conn.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
