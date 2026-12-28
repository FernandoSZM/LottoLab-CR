"""Política de ejecución del proceso. Nunca se infiere de las credenciales."""
import os


def modo():
    valor = os.environ.get("LOTTO_MODE", "demo")
    if valor not in ("local", "demo"):
        raise ValueError("LOTTO_MODE debe ser local o demo.")
    return valor


def exigir_local():
    if modo() != "local":
        raise PermissionError("Esta operación requiere LOTTO_MODE=local.")


def fuente_publica():
    if modo() != "demo":
        return None
    predeterminada = "synthetic"
    fuente = os.environ.get("LOTTO_PUBLIC_SOURCE", predeterminada)
    if fuente not in {"synthetic", "snapshot", "jps", "manual"}:
        raise ValueError("Fuente pública desconocida.")
    return fuente


def jps_autorizada():
    return fuente_publica() in (None, "jps") and os.environ.get("LOTTO_JPS_AUTHORIZED") == "1"


def intervalo_publico():
    segundos = int(os.environ.get("LOTTO_REFRESH_SECONDS", "300"))
    if not 60 <= segundos <= 86400:
        raise ValueError("Intervalo fuera de rango.")
    return segundos
