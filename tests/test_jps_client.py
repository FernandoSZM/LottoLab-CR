import json
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
import requests

from src import jps_client


FIRST = date(2025, 12, 28)
LAST = date(2025, 12, 29)


def response(status, payload=None, *, body=None, headers=None):
    result = requests.Response()
    result.status_code = status
    result.encoding = "utf-8"
    result.headers.update(headers or {})
    result._content = body if body is not None else json.dumps(payload).encode()
    return result


@pytest.fixture
def session_and_waits(monkeypatch):
    monkeypatch.setattr(jps_client, "jps_autorizada", lambda: True)
    session = Mock(spec=requests.Session)
    waits = []
    monkeypatch.setattr(jps_client, "sleep", waits.append)
    return session, waits


def test_historical_sends_inclusive_dates_and_sets_timeouts(session_and_waits):
    session, waits = session_and_waits
    session.get.return_value = response(200, [{"dia": "28", "manana": {"porcentaje": 12.5}}])

    days = jps_client.JPSClient(session).historical(FIRST, LAST)

    assert days[0]["manana"]["porcentaje"] == Decimal("12.5")
    assert isinstance(days[0]["manana"]["porcentaje"], Decimal)
    assert not waits
    session.get.assert_called_once_with(
        "https://integration.jps.go.cr/api/App/nuevostiempos/historical",
        params={"fechaInicio": "2025-12-28", "fechaFin": "2025-12-29"},
        headers={"Accept": "application/json", "Cache-Control": "no-cache"},
        timeout=(5, 20),
        allow_redirects=False,
    )


def test_progressive_waits_and_retry_after(session_and_waits):
    session, waits = session_and_waits
    session.get.side_effect = [
        requests.exceptions.Timeout(),
        response(429, headers={"Retry-After": "4"}),
        response(200, []),
    ]

    with pytest.raises(jps_client.JPSError, match="429"):
        jps_client.JPSClient(session).historical(FIRST, LAST)
    with pytest.raises(jps_client.JPSError, match="suspendidas"):
        jps_client.JPSClient(session).historical(FIRST, LAST)
    assert waits == [1] and session.get.call_count == 2


def test_transient_errors_stop_after_the_limit(session_and_waits):
    session, waits = session_and_waits
    session.get.return_value = response(503)

    with pytest.raises(jps_client.JPSError, match="HTTP 503.*3 intentos"):
        jps_client.JPSClient(session).historical(FIRST, LAST)
    assert session.get.call_count == 3
    assert waits == [1, 2]


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404])
def test_permanent_errors_and_redirects_are_not_retried(status, session_and_waits):
    session, waits = session_and_waits
    session.get.return_value = response(status)

    with pytest.raises(jps_client.JPSError, match=f"HTTP {status}"):
        jps_client.JPSClient(session).historical(FIRST, LAST)
    assert session.get.call_count == 1
    assert not waits


def test_long_retry_after_stops_without_retrying_early(session_and_waits):
    session, waits = session_and_waits
    session.get.return_value = response(429, headers={"Retry-After": "240"})

    with pytest.raises(jps_client.JPSError, match="Retry-After"):
        jps_client.JPSClient(session).historical(FIRST, LAST)
    assert session.get.call_count == 1
    assert not waits


@pytest.mark.parametrize("body", [b"<html>error</html>", b'{"dias":[]}', b"[null]", b"[{}]"])
def test_invalid_responses_are_rejected_without_retry(body, session_and_waits):
    session, waits = session_and_waits
    session.get.return_value = response(200, body=body)

    with pytest.raises(jps_client.JPSError, match="respuesta"):
        jps_client.JPSClient(session).historical(FIRST, LAST)
    assert session.get.call_count == 1
    assert not waits
