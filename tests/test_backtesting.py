from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.prediction.backtest_metrics import detallar_predicciones, resumir_backtesting, series_rendimiento
from src.prediction.backtest_storage import cargar_backtesting, guardar_backtesting
from src.prediction.backtesting import ConfiguracionBacktest, simular_backtesting
from src.prediction.features import crear_caracteristicas
from src.prediction.ml_model import CARACTERISTICAS


def sorteos(n):
    return pd.DataFrame({
        "sorteo": range(1, n + 1),
        "fecha": pd.date_range("2025-01-01", periods=n),
        "hora": "12:55",
        "numero": [f"{i % 7:02d}" for i in range(n)],
    })


def test_actualizacion_incremental_coincide_con_recalculo_y_excluye_el_objetivo():
    datos = sorteos(104)
    config = ConfiguracionBacktest(("movil-100", "bayesiano", "exponencial", "markov"), inicio=0, perfil="historico")
    resultado = simular_backtesting(datos.sample(frac=1, random_state=9), config)
    historico = datos["numero"].astype(int).to_numpy()
    for objetivo in (2, 5, 102, 104):
        anteriores = historico[:objetivo - 1]
        filas = resultado.historial.loc[resultado.historial["sorteo"] == objetivo]
        p = dict(zip(filas["estrategia"], resultado.probabilidades[filas.index]))
        for modelo, numeros in (("movil-100", anteriores[-100:]), ("bayesiano", anteriores)):
            np.testing.assert_allclose(p[modelo], (np.bincount(numeros, minlength=100) + 1) / (len(numeros) + 100))
        pesos = 2 ** (-np.arange(len(anteriores) - 1, -1, -1) / 250)
        conteos = np.bincount(anteriores, weights=pesos, minlength=100)
        np.testing.assert_allclose(p["exponencial"], (conteos + 1) / (conteos.sum() + 100))
        sucesores = anteriores[1:][anteriores[:-1] == anteriores[-1]]
        np.testing.assert_allclose(p["markov"], (np.bincount(sucesores, minlength=100) + 1) / (len(sucesores) + 100))
        assert filas["ultimo_sorteo_conocido"].eq(objetivo - 1).all()
    assert resultado.historial["sorteo"].is_monotonic_increasing
    np.testing.assert_allclose(resultado.probabilidades.sum(axis=1), 1)
    assert (resultado.probabilidades > 0).all()


def test_predicciones_previas_identicas_al_cambiar_ganadores_futuros_y_entrenar_modelos_reales():
    datos = sorteos(24)
    config = ConfiguracionBacktest(("bayesiano", "markov", "logistica", "arboles"), inicio=10, reentrenar_cada=5)
    original = simular_backtesting(datos, config)
    alterados = datos.copy()
    alterados.loc[17:20, "numero"] = "99"
    alterados.loc[23, "numero"] = None
    alterado = simular_backtesting(alterados, config)
    a = original.historial["sorteo"] <= 17
    b = alterado.historial["sorteo"] <= 17
    np.testing.assert_array_equal(original.probabilidades[a], alterado.probabilidades[b])
    assert set(original.historial["estrategia"]) == {"uniforme", "bayesiano", "markov", "logistica", "arboles"}
    logistica = original.historial.loc[original.historial["estrategia"] == "logistica"]
    assert logistica["datos_entrenamiento"].tolist() == [7] * 5 + [12] * 5 + [17] * 4
    assert original.metadatos["ajustes_por_modelo"] == 3


def test_reproducibilidad_y_persistencia(tmp_path):
    datos = sorteos(12)
    config = ConfiguracionBacktest(("bayesiano", "markov"), inicio=0)
    resultado = simular_backtesting(datos, config)
    repeticion = simular_backtesting(datos.iloc[::-1], config)
    np.testing.assert_array_equal(resultado.probabilidades, repeticion.probabilidades)
    assert resultado.metadatos["sha256_historial"] == repeticion.metadatos["sha256_historial"]
    ruta = guardar_backtesting(resultado, tmp_path)
    guardado = cargar_backtesting(ruta)
    pd.testing.assert_frame_equal(resultado.historial, guardado.historial)
    np.testing.assert_array_equal(guardado.probabilidades, resultado.probabilidades)
    assert guardado.historial["ganador"].iloc[0] == "01"
    assert guardado.metadatos["tipo"] == "simulacion_retrospectiva"
    assert (ruta / "por_anio.csv").is_file() and (ruta / "por_horario.csv").is_file()
    with pytest.raises(FileExistsError):
        guardar_backtesting(resultado, tmp_path)


def test_huecos_ambiguedades_corte_y_primer_sorteo_evaluable():
    datos = sorteos(11).drop(index=2)
    datos.loc[5, "fecha"] = datos.loc[4, "fecha"]
    datos.loc[9, "numero"] = None
    resultado = simular_backtesting(datos, ConfiguracionBacktest(("markov",), inicio=0))
    assert resultado.historial["sorteo"].unique().tolist() == [2, 8, 9]
    assert set(resultado.exclusiones["motivo"]) == {
        "dato inválido", "cronología ambigua", "predecesores consecutivos insuficientes",
    }
    sin_lags = simular_backtesting(datos, ConfiguracionBacktest(("uniforme",), inicio=0, hasta=date(2025, 1, 2)))
    assert sin_lags.historial["sorteo"].tolist() == [1, 2]
    assert pd.isna(sin_lags.historial.loc[0, "ultimo_sorteo_conocido"])


def test_duplicado_futuro_no_cambia_la_prediccion_pasada():
    datos = sorteos(8)
    config = ConfiguracionBacktest(("bayesiano", "markov"), inicio=0)
    original = simular_backtesting(datos, config)
    datos.loc[7, "sorteo"] = 2
    alterado = simular_backtesting(datos, config)
    np.testing.assert_array_equal(original.probabilidades[:6], alterado.probabilidades[:6])
    assert alterado.exclusiones["motivo"].iloc[-1] == "cronología ambigua"


def test_prefijo_con_huecos_y_empates_horarios_resiste_agregar_y_editar_el_futuro():
    datos = sorteos(43).drop(index=[5, 26])
    datos.loc[13, "fecha"] = datos.loc[12, "fecha"]
    datos.loc[19, "numero"] = None
    prefijo = datos.loc[:24]
    config = ConfiguracionBacktest(("bayesiano", "markov", "logistica", "arboles"),
                                   inicio=5, reentrenar_cada=5)
    original = simular_backtesting(prefijo, config)
    datos.loc[29, "sorteo"] = 4
    datos.loc[32, "fecha"] = datos.loc[31, "fecha"]
    datos.loc[34, "numero"] = "99"
    datos.loc[41, ["fecha", "numero"]] = [pd.NaT, None]
    extendido = simular_backtesting(datos.sample(frac=1, random_state=12), config)
    hasta = prefijo["fecha"].max()
    pasadas = extendido.historial["fecha"] <= hasta
    pd.testing.assert_frame_equal(
        original.historial.drop(columns="ejecucion"),
        extendido.historial.loc[pasadas].drop(columns="ejecucion").reset_index(drop=True),
    )
    np.testing.assert_array_equal(original.probabilidades, extendido.probabilidades[pasadas])
    pd.testing.assert_frame_equal(
        original.exclusiones, extendido.exclusiones.loc[extendido.exclusiones["fecha"] <= hasta].reset_index(drop=True),
    )
    a = crear_caracteristicas(prefijo)
    b = crear_caracteristicas(datos)
    pd.testing.assert_frame_equal(a, b.loc[b["fecha"] <= hasta].reset_index(drop=True))
    assert {6, 7, 8, 9, 13, 14, 15, 16, 17, 20, 21, 22, 23}.isdisjoint(a["sorteo"])
    con_otro_ganador = prefijo.copy()
    con_otro_ganador.loc[24, "numero"] = "99"
    pd.testing.assert_frame_equal(crear_caracteristicas(con_otro_ganador)[CARACTERISTICAS], a[CARACTERISTICAS])


def test_perfil_del_predictor_reproduce_su_suavizado_y_archiva_su_configuracion():
    datos = sorteos(18)
    comun = dict(estrategias=("markov", "logistica"), inicio=10)
    actual = simular_backtesting(datos, ConfiguracionBacktest(**comun))
    historico = simular_backtesting(datos, ConfiguracionBacktest(**comun, perfil="historico"))
    for resultado, intensidad, c in [(actual, 300, 1e-5), (historico, 100, .01)]:
        assert resultado.metadatos["parametros"]["markov"]["intensidad"] == intensidad
        assert resultado.metadatos["parametros"]["logistica"]["C"] == c
        observados = datos.loc[:9, "numero"].astype(int).to_numpy()
        sucesores = observados[1:][observados[:-1] == observados[-1]]
        primera = resultado.historial.query("estrategia == 'markov'").index[0]
        np.testing.assert_allclose(
            resultado.probabilidades[primera],
            (np.bincount(sucesores, minlength=100) + intensidad / 100) / (len(sucesores) + intensidad),
        )
    with pytest.raises(ValueError, match="perfil"):
        simular_backtesting(datos, ConfiguracionBacktest(perfil="desconocido"))


def test_log_loss_brier_empates_aciertos_rachas_y_series():
    p = np.full((4, 100), 0.01)
    detalle = detallar_predicciones(p, ["00", "09", "19", "01"])
    assert detalle["posicion_ganador"].tolist() == [1, 10, 20, 2]
    assert detalle["top_5"].iloc[0] == "00 01 02 03 04"
    assert detalle["empate_top_5"].all()
    np.testing.assert_allclose(detalle["esperado_top_5"], 0.05)
    np.testing.assert_allclose(detalle["log_loss"], np.log(100))
    np.testing.assert_allclose(detalle["brier"], 0.99)
    historial = detalle.assign(estrategia="uniforme", **sorteos(4)[["fecha", "hora", "sorteo"]])
    resumen = resumir_backtesting(historial).iloc[0]
    assert resumen["aciertos_top_5"] == resumen["fallos_top_5"] == 2
    assert resumen["racha_fallos_top_5"] == 2 and resumen["racha_aciertos_top_5"] == 1
    assert resumen["ic95_inf_top_5"] < 0.5 < resumen["ic95_sup_top_5"]
    assert resumen["delta_esperado_top_5"] == 0
    assert resumen["delta_tasa_top_5"] == 0
    assert resumen["delta_tasa_vs_teorico_top_5"] == pytest.approx(0.45)
    assert resumen["delta_esperado_vs_teorico_top_5"] == 0
    series = series_rendimiento(historial, ventana=2)
    np.testing.assert_allclose(series["movil"], [np.nan, 0.5, 0, 0.5])
    np.testing.assert_allclose(series["movil_aleatoria"], [np.nan, 0.05, 0.05, 0.05])
    np.testing.assert_allclose(series["acumulada_aleatoria"], 0.05)

    parcial = np.zeros((1, 100))
    parcial[0, [0, 1, 2, 3]] = [0.4, 0.2, 0.2, 0.2]
    fila = detallar_predicciones(parcial, [3]).iloc[0]
    assert fila["empate_top_3"] and not fila["acierto_top_3"]
    assert fila["esperado_top_3"] == pytest.approx(2 / 3)
    assert fila["brier"] == pytest.approx(0.88)


def test_muestra_insuficiente_se_guarda_y_configuracion_invalida_se_rechaza(tmp_path):
    datos = sorteos(4)
    corrida = simular_backtesting(datos)
    assert corrida.historial.empty and len(corrida.exclusiones) == 4
    assert cargar_backtesting(guardar_backtesting(corrida, tmp_path)).historial.empty
    with pytest.raises(ValueError, match="período inicial"):
        simular_backtesting(datos, ConfiguracionBacktest(inicio=-1))
