from datetime import date, datetime, time
from decimal import Decimal
from hashlib import sha256
from unittest.mock import MagicMock, Mock

import pytest
import requests

from src import data_sync, db_loader
from src.data_validator import missing_id_ranges, normalize_api_draw
from src.jps_client import JPSError


DAY = date(2025, 12, 28)
NEXT = date(2025, 12, 29)


def draw(draw_id, *, timestamp="2025-12-28T19:30:00", number="09", **fields):
    return {"numeroSorteo": draw_id, "fecha": timestamp, "numero": number, **fields}


def client_with_days(*days):
    client = Mock()
    client.historical.return_value = list(days)
    return client


def test_download_uses_real_timestamps_and_preserves_winning_and_mega_digits():
    client = client_with_days(
        {
            "dia": DAY.isoformat(),
            "manana": None,
            "mediaTarde": draw("23229", timestamp="2025-12-28T12:38:17", number=0, meganNumero="09"),
            "especial": [
                draw(23230, timestamp="2025-12-29T00:24:23Z", number="09", meganNumero=0,
                     in_reventado=False, porcentaje=0, estado=1, vigencia="2026-01-28"),
                draw(23231, timestamp="2025-12-28T20:05:00", number=4, meganNumero=None),
            ],
            "tarde": draw(23232, timestamp="2025-12-28T22:14:07.1234567", number="00"),
        },
        {"dia": NEXT.isoformat(), "manana": None, "tarde": []},
    )
    download = data_sync._download(client, DAY, NEXT, 30)

    assert download.count == 4
    first, special, third, last = download.draws.values()
    assert (first.winning_number, first.mega_number, first.draw_time) == ("00", "09", time(12, 38, 17))
    assert (special.winning_number, special.mega_number, special.draw_time) == ("09", "00", time(18, 24, 23))
    assert special.draw_date == DAY
    assert special.is_reventado is False
    assert special.prize_multiplier == Decimal("0")
    assert special.draw_status == 1
    assert special.valid_until == date(2026, 1, 28)
    assert third.mega_number is None
    assert last.draw_time == time(22, 14, 7, 123456)
    assert not download.invalid


@pytest.mark.parametrize(("status", "validity", "expected_status", "expected_date"), [
    (0, "2026-01-28", 0, date(2026, 1, 28)),
    ("-2", "2026-01-28T00:00:00Z", -2, date(2026, 1, 28)),
    (None, None, None, None),
])
def test_status_and_validity_normalize_to_postgres_types(status, validity, expected_status, expected_date):
    record, malformed = normalize_api_draw(draw(1, estado=status, vigencia=validity), DAY, DAY)
    assert not malformed
    assert record.draw_status == expected_status
    assert record.valid_until == expected_date


@pytest.mark.parametrize(("status", "validity"), [
    (True, True),
    ("pendiente", "28/01/2026"),
    (2**31, "2026-02-30"),
    (1.5, 30),
])
def test_unsupported_status_and_validity_are_reported_as_optional(status, validity):
    record, malformed = normalize_api_draw(draw(1, estado=status, vigencia=validity), DAY, DAY)
    assert malformed == ["estado", "vigencia"]
    assert record.draw_status is record.valid_until is None


def test_missing_core_values_are_invalid_and_bad_optional_values_are_reported():
    client = client_with_days({
        "dia": DAY.isoformat(),
        "manana": [
            draw(1, number=None, meganNumero="09"),
            draw(2, timestamp=DAY.isoformat()),
            draw(3, timestamp="2025-12-30T19:30:00"),
            draw(4, number=True),
            draw(5, number="100"),
            draw(0, number=0),
            {"fecha": "2025-12-28T10:59:00", "numero": 9},
            "pendiente",
            draw(6, meganNumero=100, in_reventado=2, porcentaje="NaN", colorBolita=None),
        ],
    })
    download = data_sync._download(client, DAY, DAY, 30)

    assert download.count == 9
    assert len(download.invalid) == 8
    assert len(download.invalid_metadata) == 1
    assert "meganNumero, in_reventado, porcentaje" in download.invalid_metadata[0]
    assert download.draws[6].winning_number == "09"
    assert download.draws[6].mega_number is None
    assert download.draws[6].is_reventado is None
    assert download.draws[6].prize_multiplier is None
    assert download.draws[6].ball_color is None


def test_reconciles_duplicates_conflicts_overlaps_and_gaps_across_blocks(monkeypatch):
    waits = []
    monkeypatch.setattr(data_sync, "sleep", waits.append)
    client = Mock()
    client.historical.side_effect = [
        [{
            "dia": DAY.isoformat(),
            "manana": [
                draw(10, meganNumero="00"),
                draw(10, in_reventado=False),
                draw(11, number="00"),
                draw(12, meganNumero="04"),
            ],
        }],
        [{
            "dia": NEXT.isoformat(),
            "tarde": [
                draw(11, timestamp="2025-12-29T19:30:00"),
                draw(14, timestamp="2025-12-29T19:30:00", colorBolita="Roja"),
                draw(15, timestamp="2025-12-29T22:30:00"),
            ],
        }],
    ]
    download = data_sync._download(client, DAY, NEXT, 1)
    stored = {
        8: {"draw_date": date(2025, 12, 27), "draw_time": time(19, 30), "winning_number": "09"},
        10: {"draw_date": DAY, "draw_time": time(19, 30), "winning_number": "09"},
        12: {"draw_date": DAY, "draw_time": time(19, 30), "winning_number": "08"},
        14: {"draw_date": DAY, "draw_time": time(19, 30), "winning_number": "09"},
        16: {"draw_date": NEXT, "draw_time": time(23, 30), "winning_number": "00"},
        17: {"draw_date": date(2025, 12, 30), "draw_time": time(19, 30), "winning_number": "09"},
    }
    report = data_sync._compare(download, stored, DAY, NEXT, (8, 17))

    assert client.historical.call_args_list == [((DAY, DAY), {}), ((NEXT, NEXT), {})]
    assert waits == [1]
    assert download.count == 7
    assert download.duplicates == {10: 1, 11: 1}
    assert [record.draw_id for record in report.new] == [15]
    assert report.existing == 3
    assert len(report.enrichments) == 1
    assert report.enrichments[0].mega_number == "00"
    assert report.enrichments[0].is_reventado is False
    assert report.discrepancies.keys() == {11, 12, 14, 16}
    assert "winning_number" in report.discrepancies[12]
    assert "draw_date" in report.discrepancies[14]
    assert report.gaps == [(9, 9), (11, 11), (13, 13)]
    assert report.preexisting_gaps == report.gaps
    assert not report.new_gaps
    assert report.blocked


def test_metadata_conflict_leaves_the_whole_existing_record_untouched():
    client = client_with_days({"dia": DAY.isoformat(), "manana": draw(10, meganNumero="09", in_reventado=True)})
    download = data_sync._download(client, DAY, DAY, 30)
    stored = {
        10: {"draw_date": DAY, "draw_time": time(19, 30), "winning_number": "09", "mega_number": "00"},
    }

    result = data_sync._compare(download, stored, DAY, DAY, (10, 10))

    assert "mega_number" in result.discrepancies[10]
    assert not result.enrichments
    assert result.blocked


def test_splitting_existing_gap_does_not_hide_a_gap_beyond_database_bounds():
    client = client_with_days({"dia": DAY.isoformat(), "manana": [draw(12), draw(15), draw(22)]})
    download = data_sync._download(client, DAY, DAY, 30)
    stored = {
        10: {"draw_date": date(2025, 12, 27)},
        20: {"draw_date": date(2025, 12, 27)},
    }

    report = data_sync._compare(download, stored, DAY, DAY, (10, 20))

    assert report.preexisting_gaps == [(11, 11), (13, 14), (16, 19)]
    assert report.new_gaps == [(21, 21)]
    assert report.blocked


def test_id_gap_detection_does_not_enumerate_large_ranges():
    assert missing_id_ranges([]) == []
    assert missing_id_ranges([10**12, 2, 2, 1]) == [(3, 10**12 - 1)]


def test_blocks_default_to_30_days_with_no_overlaps():
    assert list(data_sync.date_blocks(date(2026, 1, 1), date(2026, 3, 4), 30)) == [
        (date(2026, 1, 1), date(2026, 1, 30)),
        (date(2026, 1, 31), date(2026, 3, 1)),
        (date(2026, 3, 2), date(2026, 3, 4)),
    ]


def test_cli_defaults_to_read_only_and_uses_latest_date_inclusively(monkeypatch, capsys):
    connection = MagicMock()
    connection.__enter__.return_value = connection
    monkeypatch.setattr(db_loader, "connect_db", lambda: connection)
    monkeypatch.setattr(db_loader, "latest_draw_date", lambda conn: DAY)
    monkeypatch.setattr(db_loader, "draw_columns", lambda conn: set())
    monkeypatch.setattr(db_loader, "read_draws_for_sync", lambda *args: {})
    monkeypatch.setattr(db_loader, "draw_ids_around_range", lambda *args: set())
    monkeypatch.setattr(db_loader, "draw_id_bounds", lambda conn: (None, None))
    write = Mock()
    monkeypatch.setattr(db_loader, "write_synced_draws", write)
    client = client_with_days({"dia": DAY.isoformat(), "tarde": draw(1)})
    monkeypatch.setattr(data_sync, "JPSClient", lambda session, **kwargs: client)

    assert data_sync.main(["--end-date", DAY.isoformat()]) == 0

    client.historical.assert_called_once_with(DAY, DAY)
    assert connection.read_only is True
    write.assert_not_called()
    assert "Nuevos · 1" in capsys.readouterr().out


@pytest.mark.parametrize(("first_body", "exit_status"), [
    (b'[ {"dia":"2025-12-28", "manana":null, "tarde":[] } ]\n', 0),
    (b" [ ]\n", 2),
    (b'{"error":"estructura incorrecta"}\n', 1),
])
def test_dry_run_archives_original_json_even_when_it_rejects_a_block(
    monkeypatch, tmp_path, first_body, exit_status,
):
    second_body = b'[{"dia":"2025-12-29","tarde":{"numeroSorteo":1,"fecha":"2025-12-29T22:33:00","numero":"09","porcentaje":70.00}}]\n'
    session = MagicMock()
    session.__enter__.return_value = session
    responses = []
    for body in (first_body, second_body):
        response = requests.Response()
        response.status_code = 200
        response._content = body
        responses.append(response)
    session.get.side_effect = responses
    monkeypatch.setattr(data_sync.requests, "Session", lambda: session)
    monkeypatch.setattr("src.jps_client.jps_autorizada", lambda: True)
    monkeypatch.setattr(data_sync, "AUDIT_DIR", tmp_path / "jps")
    monkeypatch.setattr(data_sync, "sleep", lambda _: None)
    connection = MagicMock()
    connection.__enter__.return_value = connection
    monkeypatch.setattr(db_loader, "connect_db", lambda: connection)
    monkeypatch.setattr(db_loader, "draw_columns", lambda conn: set())
    monkeypatch.setattr(db_loader, "read_draws_for_sync", lambda *args: {})
    monkeypatch.setattr(db_loader, "draw_ids_around_range", lambda *args: set())
    monkeypatch.setattr(db_loader, "draw_id_bounds", lambda conn: (None, None))
    write = Mock()
    monkeypatch.setattr(db_loader, "write_synced_draws", write)

    args = ["--start-date", DAY.isoformat(), "--end-date", NEXT.isoformat(), "--block-days", "1", "--dry-run"]
    assert data_sync.main(args) == exit_status

    archived = sorted(data_sync.AUDIT_DIR.glob("*.json"), key=lambda file: file.name.split("_")[1])
    expected = [(DAY, first_body)]
    if exit_status != 1:
        expected.append((NEXT, second_body))
    assert len(archived) == len(expected)
    for file, (day, body) in zip(archived, expected):
        assert file.read_bytes() == body
        timestamp, start, end, checksum = file.stem.split("_")
        datetime.strptime(timestamp, "%Y%m%dT%H%M%S.%fZ")
        assert start == end == day.isoformat()
        assert checksum == sha256(body).hexdigest()
    write.assert_not_called()


def test_aborts_before_any_write_if_a_later_api_block_fails(monkeypatch):
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connect = Mock(return_value=connection)
    monkeypatch.setattr(db_loader, "connect_db", connect)
    monkeypatch.setattr(db_loader, "draw_columns", lambda conn: db_loader.SYNC_COLUMNS)
    monkeypatch.setattr(data_sync, "sleep", lambda seconds: None)
    write = Mock()
    monkeypatch.setattr(db_loader, "write_synced_draws", write)
    client = Mock()
    client.historical.side_effect = [
        [{"dia": DAY.isoformat(), "tarde": draw(1)}],
        JPSError("HTTP 403"),
    ]

    with pytest.raises(JPSError, match="HTTP 403"):
        data_sync.sync(client, start=DAY, end=NEXT, block_days=1, apply=True)

    assert connect.call_count == 1
    assert connection.read_only is True
    write.assert_not_called()
