import json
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
        for attempt in range(self.attempts):
            retry_after = 0.0
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers={"Accept": "application/json"},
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
                retry_after = _retry_after(response.headers.get("Retry-After"))

            if attempt + 1 == self.attempts:
                raise JPSError(f"{error} después de {self.attempts} intentos")
            if retry_after > 60:
                raise JPSError(f"{error}, Retry-After supera los 60 segundos")
            sleep(max(min(2**attempt, 60), retry_after))


def obtener_ultimo_resultado():
    """Conserva la prueba de conexión con el endpoint de desarrollo."""
    url = "https://dev.integration.jps.go.cr/api/App/nuevostiempos/last"
    print(f"LottoLab CR - Prueba de conexión con JPS\nConsultando: {url}")
    try:
        with requests.Session() as session:
            datos = _decode_json(JPSClient(session)._get_response(url))
        print(json.dumps(datos, indent=4, ensure_ascii=False, default=str)[:4000])
    except JPSError as error:
        print(f"Error: {error}.")


if __name__ == "__main__":
    obtener_ultimo_resultado()
