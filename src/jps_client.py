if __package__:
    from .runtime import exigir_local, jps_autorizada
else:
    from runtime import exigir_local, jps_autorizada

import json
import os
from collections import deque
from threading import Lock
from time import monotonic
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from time import sleep

import requests


BASE_URL = "https://integration.jps.go.cr"
HISTORICAL_URL = f"{BASE_URL}/api/App/nuevostiempos/historical"
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


class JPSError(RuntimeError):
    """La consulta a la JPS no se pudo completar."""


def _retry_after(value):
    if not value:
        return 0.0
    if value.isascii() and value.isdecimal():
        # El llamador impone un límite de espera incluso para valores enormes.
        return float(value)
    try:
        until = parsedate_to_datetime(value)
    except (ValueError, OverflowError):
        return 0.0
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return max(0.0, (until - datetime.now(timezone.utc)).total_seconds())


def _decode_json(response):
    try:
        return response.json(parse_float=Decimal)
    except (ValueError, InvalidOperation, RecursionError):
        raise JPSError("la respuesta no contiene JSON válido") from None


class ControlJPS:
    """Una cola por proceso para los tres recursos autorizados, sin reintentar bloqueos."""
    def __init__(self):
        self.lock = Lock()
        self.inicios = deque()
        self.suspendido = 0

    def get(self, sesion, url, **kwargs):
        if not jps_autorizada():
            raise PermissionError("Consultas JPS deshabilitadas.")
        if url not in (HISTORICAL_URL, "https://jps.go.cr/", "https://jps.go.cr/resultados/nuevos-tiempos-reventados"):
            raise PermissionError("Destino no autorizado.")
        with self.lock:
            ahora = monotonic()
            while self.inicios and self.inicios[0] <= ahora - 60:
                self.inicios.popleft()
            if ahora < self.suspendido:
                raise JPSError("Consultas suspendidas por el proveedor.")
            try:
                limite = int(os.getenv("LOTTO_JPS_RPM", "20"))
            except ValueError:
                raise JPSError("Configuración de límite inválida.") from None
            if not 1 <= limite <= 120 or len(self.inicios) >= limite:
                raise JPSError("Límite de consultas alcanzado.")
            self.inicios.append(ahora)
            respuesta = sesion.get(url, **kwargs)
            codigo = respuesta.status_code
            espera = _retry_after(respuesta.headers.get("Retry-After")) if codigo != 200 else 0
            if codigo in (401, 403, 429, 451) or espera:
                self.suspendido = monotonic() + max(espera, 300)
                raise JPSError(f"HTTP {codigo} · consultas suspendidas por restricción o Retry-After")
            return respuesta


acceso = ControlJPS()


class JPSClient:
    def __init__(self, session, *, timeout=(5, 20), attempts=3, archive=None):
        if attempts < 1:
            raise ValueError("Se requiere al menos un intento.")
        self.session = session
        self.timeout = timeout
        self.attempts = attempts
        self.archive = archive

    def historical(self, start: date, end: date) -> list[dict]:
        if start > end:
            raise ValueError("La fecha inicial debe ser anterior o igual a la final.")
        params = {"fechaInicio": start.isoformat(), "fechaFin": end.isoformat()}
        try:
            response = self._get_response(HISTORICAL_URL, params=params)
            downloaded_at = datetime.now(timezone.utc)
            days = _decode_json(response)
            if self.archive is not None:
                self.archive(start, end, downloaded_at, response.content)
            if not isinstance(days, list) or any(
                not isinstance(day, dict) or "dia" not in day for day in days
            ):
                raise JPSError("la respuesta histórica no es una lista de días válida")
            return days
        except JPSError as error:
            raise JPSError(f"JPS del {start} al {end}: {error}.") from None

    def _get_response(self, url, *, params=None):
        if not jps_autorizada():
            raise PermissionError("Consultas JPS deshabilitadas.")
        if url != HISTORICAL_URL:
            raise PermissionError("Destino no autorizado.")
        publico = self.archive is None
        if not publico:
            exigir_local()
        for attempt in range(self.attempts):
            try:
                response = acceso.get(self.session,
                    url,
                    params=params,
                    headers={"Accept": "application/json", **({"Cache-Control": "no-cache"} if publico else {})},
                    timeout=self.timeout,
                    allow_redirects=False,
                )
            except requests.exceptions.SSLError:
                raise JPSError("no se pudo verificar la conexión TLS") from None
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                error = "error transitorio de conexión"
            except requests.exceptions.RequestException:
                raise JPSError("falló la solicitud HTTP") from None
            else:
                status = response.status_code
                if status == 200:
                    return response
                error = f"HTTP {status}"
                if status not in TRANSIENT_STATUS:
                    raise JPSError(error)

            if attempt + 1 == self.attempts:
                raise JPSError(f"{error} después de {self.attempts} intentos")
            sleep(min(2**attempt, 60))
