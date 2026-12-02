import numpy as np
import pandas as pd
import pytest

from src.analysis.randomness import ConfiguracionAzar, analizar_azar
from src.analysis.randomness_stats import ajustar_holm, distancia_js, entropia, rachas_binarias
from src.analysis.randomness_storage import cargar_azar, guardar_azar


def historial(numeros):
    n = len(numeros)
    instantes = pd.date_range("2021-01-01 12:00", periods=n, freq="12h")
    return pd.DataFrame({
        "sorteo": np.arange(1, n + 1), "fecha": instantes.normalize(), "hora": instantes.strftime("%H:%M"),
        "numero": numeros,
    })


def test_familias_uniformes_sinteticas_y_reproducibilidad():
    numeros = np.random.default_rng(45).integers(0, 100, 4000)
    datos = historial(numeros)
    config = ConfiguracionAzar(permutaciones=199, semilla=9, max_retardo=10)
    resultado = analizar_azar(datos, config)
    revisado = analizar_azar(datos.sample(frac=1, random_state=5), config)
    pd.testing.assert_frame_equal(resultado.pruebas, revisado.pruebas)
    assert resultado.metadatos["sha256_historial_normalizado"] == revisado.metadatos["sha256_historial_normalizado"]
    pruebas = resultado.pruebas.set_index(["familia", "variable", "contraste"])
    marginal = pruebas.loc[("entropia", "numero", "Distribución equiprobable")]
    assert marginal["entropia_normalizada"] > .99
    assert marginal["entropia_bits"] < marginal["entropia_miller_madow_bits"]
    assert marginal["p_ajustado"] > .05
    dependencia = pruebas.loc[("informacion_mutua", "numero", "1")]
    assert abs(dependencia["efecto"]) < .03
    assert dependencia["estadistico"] > .5
    assert dependencia["entropia_condicional_corregida_bits"] > dependencia["entropia_condicional_bits"]
    assert not pruebas["clasificacion"].eq("Candidato para validación predictiva").any()


def test_detecta_dependencia_y_cambio_artificiales():
    rng = np.random.default_rng(836)
    valores = rng.integers(0, 100, 2400)
    copias = rng.random(len(valores)) < .75
    for i in range(1, len(valores)):
        if copias[i]:
            valores[i] = valores[i - 1]
    config = ConfiguracionAzar(permutaciones=399, semilla=7, max_retardo=10)
    pruebas = analizar_azar(historial(valores), config).pruebas
    acf = pruebas.query("familia == 'acf' and variable == 'numero' and retardo == 1").iloc[0]
    assert acf["efecto"] > .65 and acf["p_ajustado"] < .05
    assert acf["clasificacion"] == "Candidato para validación predictiva"
    im = pruebas.query("familia == 'informacion_mutua' and variable == 'decena' and retardo == 1").iloc[0]
    assert im["efecto"] > 1.5 and im["p_ajustado"] <= .05
    transicion = pruebas.query("familia == 'transiciones' and variable == 'decena → decena'").iloc[0]
    assert transicion["efecto"] > .65 and transicion["p_ajustado"] < .05

    cambio = np.r_[rng.integers(0, 50, 400), rng.integers(50, 100, 400)]
    temporal = analizar_azar(historial(cambio), config).pruebas
    corte = temporal.query("familia == 'ventanas' and variable == 'decena' and ventana == 100").iloc[0]
    assert corte["efecto"] == pytest.approx(1)
    assert corte["p_ajustado"] <= .05
    assert corte["sorteo_cambio"] == 401


def test_respeta_huecos_y_ambiguedades_y_guarda_informe(tmp_path):
    datos = historial([11, 22, 33, 44, 55, 66, 77, 88]).drop(index=2)
    datos.loc[5, ["fecha", "hora"]] = datos.loc[4, ["fecha", "hora"]]
    datos.loc[7, "numero"] = -1
    resultado = analizar_azar(datos, ConfiguracionAzar(permutaciones=9, max_retardo=4))
    assert resultado.metadatos["longitudes_tramos"] == [2, 1, 1]
    assert resultado.metadatos["filas_ambiguas"] == 2
    assert resultado.metadatos["filas_invalidas"] == 1
    matrices = resultado.transiciones
    for _, tabla in matrices.groupby("transicion"):
        assert len(tabla) == 100
        arista = tabla.loc[tabla["conteo"] == 1].iloc[0]
        assert arista[["origen", "destino", "probabilidad"]].tolist() == [1, 2, 1.0]
    pares = resultado.pruebas.query("familia == 'acf' and variable == 'numero'")
    assert pares["n"].tolist() == [1, 0, 0, 0]
    assert pares["p"].isna().all()
    ruta = guardar_azar(resultado, tmp_path)
    assert ruta != guardar_azar(resultado, tmp_path)
    guardado = cargar_azar(ruta)
    assert guardado.ventanas.empty
    assert (ruta / "informe.md").is_file()
    assert guardado.metadatos == resultado.metadatos
    np.testing.assert_allclose(guardado.pruebas["p"], resultado.pruebas["p"], equal_nan=True)


def test_calculos_elementales():
    np.testing.assert_allclose(ajustar_holm([.04, np.nan, .01, .03]), [.06, np.nan, .03, .06])
    assert entropia(np.ones(4, dtype=int)) == 2
    assert distancia_js(np.array([1, 0]), np.array([0, 1])) == pytest.approx(1)
    serie = np.array([True, False, True, False, True, True])[:, None]
    observadas, esperadas, _, _ = rachas_binarias(serie, [slice(0, 4), slice(4, 6)])
    assert observadas[0] == 5
    assert esperadas[0] == 4
