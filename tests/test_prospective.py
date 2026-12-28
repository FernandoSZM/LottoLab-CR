import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import numpy as np
import pandas as pd
import pytest

from scripts import predicciones_prospectivas
from src.prediction.backtesting import ConfiguracionBacktest, simular_backtesting
from src.prospective import calendar
from src.prospective.engine import PRIMER_SORTEO, ErrorProspectivo, pronosticar_corte


def sorteos(n=1005):
    return pd.DataFrame({
        "sorteo": range(PRIMER_SORTEO, PRIMER_SORTEO + n), "fecha": pd.date_range("2024-01-01", periods=n, freq="h").normalize(),
        "hora": [f"{i % 24:02d}:55:00" for i in range(n)],
        "numero": np.random.default_rng(19).integers(0, 100, n),
    })


def test_pronosticos_iguales_al_backtesting_para_el_mismo_corte():
    datos = sorteos()
    espera = simular_backtesting(datos, ConfiguracionBacktest(inicio=1004))
    corte = pronosticar_corte(datos.iloc[:-1], PRIMER_SORTEO + 1003)
    assert len(corte.pronosticos) == 8 and corte.total == 1004
    assert len(corte.huella) == 64
    for i, pronostico in enumerate(corte.pronosticos):
        fila = espera.historial.iloc[i]
        assert fila["estrategia"] == pronostico.estrategia
        assert json.loads(fila["configuracion"]) == pronostico.configuracion
        assert fila["datos_entrenamiento"] == pronostico.muestra
        np.testing.assert_array_equal(espera.probabilidades[i], pronostico.probabilidades)
        assert fila["top_10"] == " ".join(f"{n:02d}" for n in pronostico.top_10)
    assert corte.huella == pronosticar_corte(datos.iloc[:-1].iloc[::-1], PRIMER_SORTEO + 1003).huella


def test_huecos_historicos_y_sufijo_ambiguo_impiden_pronosticar():
    datos = sorteos()
    with pytest.raises(ErrorProspectivo, match="huecos"):
        pronosticar_corte(datos.drop(index=3), PRIMER_SORTEO + 1004)
    with pytest.raises(ErrorProspectivo, match="huecos"):
        pronosticar_corte(datos.iloc[1:], PRIMER_SORTEO + 1004)
    with pytest.raises(ErrorProspectivo, match="consecutivos"):
        pronosticar_corte(datos.iloc[:999], PRIMER_SORTEO + 998)
    datos.loc[6, "hora"] = datos.loc[5, "hora"]
    with pytest.raises(ErrorProspectivo, match="consecutivos"):
        pronosticar_corte(datos, PRIMER_SORTEO + 1004)
    with pytest.raises(ErrorProspectivo, match="último sorteo"):
        pronosticar_corte(datos, PRIMER_SORTEO + 1003)


def documento(eventos, ahora, url=calendar.PAGINA, edad="0"):
    from email.utils import format_datetime
    texto = "\n".join(json.dumps(x) for x in eventos + [dict(tipoSorteoCode="nuevostiempos",
            numeroSorteo=41, fecha="2026-12-23T19:30:00", numero="07")])
    partes = [texto[:40], texto[40:]]
    cuerpo = "".join(f"<script>self.__next_f.push({json.dumps([1, p], separators=(',', ':'))})</script>"
                     for p in partes).encode()
    return calendar.Documento(url, cuerpo, ahora, {"Date": format_datetime(ahora), "Age": edad})


def agenda():
    return [{"tipoLoteria": "Tiempos", "numeroSorteo": i,
             "fechaRealizacion": f"2026-12-{dia}T00:00:00", "horaRealizacion": hora}
            for i, dia, hora in [(41, 23, "19:30"), (42, 24, "17:00"), (43, 26, "12:55")]]


def test_constancia_exige_hora_local_hash_y_procedencia(tmp_path):
    ahora = datetime(2026, 12, 24, 17, tzinfo=timezone.utc)
    docs = [documento(agenda(), ahora, url) for url in (calendar.PAGINA, calendar.PORTADA)]
    anterior = datetime(2026, 12, 24, 1, 30, tzinfo=timezone.utc)
    cita = calendar.verificar(41, anterior, "07", docs)
    assert cita.objetivo.hour == 17 and cita.objetivo.utcoffset() == timedelta(hours=-6)
    assert cita.esperado == 42 and cita.especial
    docs[0].archivar(tmp_path)
    assert sha256(next(tmp_path.glob("*.bin")).read_bytes()).hexdigest() == cita.huella
    meta = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert meta["cabeceras"]["Age"] == "0" and meta["url"] == calendar.PAGINA
    with pytest.raises(ErrorProspectivo):
        calendar.verificar(41, anterior, "07", docs[::-1])


@pytest.mark.parametrize("caso", ["vacio", "irrelevante", "omitido", "cache", "estructura", "otro_juego",
                                  "conflicto", "fuente_distinta", "atrasado", "sin_fecha", "anterior", "publicacion_atrasada"])
def test_calendario_bloquea_datos_inciertos(caso):
    from dataclasses import replace
    ahora = datetime(2026, 12, 24, 17, tzinfo=timezone.utc)
    anterior = datetime(2026, 12, 24, 1, 30, tzinfo=timezone.utc)
    items = agenda()
    if caso == "publicacion_atrasada":
        items.append(dict(tipoSorteoCode="nuevostiempos", numeroSorteo=42,
                          fecha="2026-12-24T10:30:00", numero="01"))
    if caso == "omitido":
        items.pop(1)
    if caso == "otro_juego":
        items[1]["tipoLoteria"] = "3Monazos"
    if caso == "estructura":
        items[1].pop("horaRealizacion")
    if caso == "conflicto":
        items.append(items[1] | {"horaRealizacion": "17:30"})
    if caso == "atrasado":
        ahora += timedelta(hours=6)
    if caso == "anterior":
        anterior -= timedelta(minutes=1)
    doc = documento(items, ahora, edad="1201" if caso=="cache" else "0")
    if caso in ("vacio", "irrelevante"):
        doc = replace(doc, cuerpo=b"" if caso == "vacio" else b"<html>texto</html>")
    if caso == "sin_fecha":
        doc = replace(doc, cabeceras={})
    otro = documento(agenda(), ahora, calendar.PORTADA)
    if caso == "fuente_distinta":
        otro = replace(otro, cuerpo=otro.cuerpo.replace(b"17:00", b"17:05"))
    with pytest.raises(ErrorProspectivo):
        calendar.verificar(41, anterior, "07", [doc, otro])


@pytest.mark.parametrize("comando", ["generar", "evaluar"])
def test_cli_es_dry_run_por_defecto(monkeypatch, capsys, comando):
    class Conexion:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def operacion(conn, *, aplicar, **kwargs):
        assert not aplicar
        return {"estado": "dry-run"} if comando == "generar" else []

    monkeypatch.setattr(predicciones_prospectivas.db_loader, "connect_db", Conexion)
    nombre = "generar" if comando == "generar" else "evaluar_pendientes"
    monkeypatch.setattr(predicciones_prospectivas.service, nombre, operacion)
    assert predicciones_prospectivas.main([comando]) == 0
    assert "dry-run" in capsys.readouterr().out


@pytest.mark.parametrize("cambio", ["distribucion", "muestra", "ranking", "codigo", "huella", "estrategia"])
def test_reproduccion_independiente_rechaza_alteraciones(cambio):
    from datetime import time
    from src.prospective.verification import verificar_lote, manifiesto, huella, EXPERIMENTO
    df = sorteos()
    corte = pronosticar_corte(df, PRIMER_SORTEO + len(df) - 1)
    filas = [(i, d.date(), time.fromisoformat(t), f"{n:02d}") for i,d,t,n in df.itertuples(index=False)]
    codigo = manifiesto()
    lote = dict(experiment_id=EXPERIMENTO, manifest=codigo, code_sha256=huella(codigo),
                history_count=corte.total, history_sha256=corte.huella, last_draw_id=corte.ultimo_sorteo)
    pred = [dict(strategy=p.estrategia, training_count=p.muestra, probabilities=list(p.probabilidades),
                 configuration=p.configuracion, model_version=p.version, top_10=list(p.top_10)) for p in corte.pronosticos]
    assert len(verificar_lote(filas, lote, pred)) == 64
    if cambio == "distribucion":
        pred[0]["probabilities"][:2] = [.015, .005]
    if cambio == "muestra":
        pred[1]["training_count"] -= 1
    if cambio == "ranking":
        pred[0]["top_10"].reverse()
    if cambio == "codigo":
        lote["code_sha256"] = "0" * 64
    if cambio == "huella":
        lote["history_sha256"] = "a" * 64
    if cambio == "estrategia":
        pred.pop()
    with pytest.raises(ErrorProspectivo):
        verificar_lote(filas, lote, pred)


def test_cliente_bloquea_red_y_archiva_respuesta_invalida(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    monkeypatch.setattr("src.jps_client.jps_autorizada", lambda: True)
    sesion = MagicMock()
    monkeypatch.setattr(calendar.requests, "Session", lambda: sesion)
    get = sesion.__enter__.return_value.get
    get.side_effect = calendar.requests.Timeout()
    with pytest.raises(ErrorProspectivo, match="HTTPS"):
        calendar.descargar(calendar.PAGINA, carpeta=tmp_path)
    get.side_effect = None
    get.return_value = MagicMock(status_code=200, content=b"", headers={"Age":"99999"})
    with pytest.raises(ErrorProspectivo, match="caché"):
        calendar.descargar(calendar.PAGINA, carpeta=tmp_path)
    assert next(tmp_path.glob("*.bin")).read_bytes() == b""
    assert get.call_args.kwargs["allow_redirects"] is False
