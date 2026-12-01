import numpy as np
import pandas as pd
import pytest

from src.prediction.markov import entrenar_markov, preparar_secuencia
from src.prediction.predictor import generar_prediccion


def historial(ids, numeros, horas=None):
    if horas is None:
        horas = [f"12:{indice:02d}" for indice in range(len(ids))]
    return pd.DataFrame({"sorteo": ids, "fecha": "2025-12-28", "hora": horas, "numero": numeros})


def test_matriz_orden_direccion_y_horarios_especiales():
    datos = historial([3, 1, 2, 4], ["00", "00", "09", "35"], ["22:24", "12:47", "16:12", "10:55"])
    datos.loc[3, "fecha"] = "2025-12-31"
    original = datos.copy(deep=True)
    modelo = entrenar_markov(preparar_secuencia(datos), 0)

    assert modelo.conteos.shape == (100, 100)
    assert modelo.muestra == 3
    assert modelo.conteos[0, 9] == modelo.conteos[9, 0] == modelo.conteos[0, 35] == 1
    assert modelo.conteos[35, 0] == 0
    assert modelo.apariciones[0] == 2
    assert modelo.probabilidades[0, 9] == modelo.probabilidades[0, 35] == 0.5
    assert list(modelo.ranking("00", 3)["Número"][:2]) == ["09", "35"]
    pd.testing.assert_frame_equal(datos, original)


def test_excluye_huecos_horarios_duplicados_e_inversiones():
    datos = historial(
        [1, 2, 3, 4, 6, 8, 7, 9, 10], range(9),
        ["12:00", "13:00", "13:00:00", "14:00", "15:00", "16:00", "17:00", "18:00", "19:00"],
    )
    modelo = entrenar_markov(preparar_secuencia(datos))

    assert modelo.muestra == 1
    assert modelo.conteos[7, 8] == 1
    assert modelo.exclusiones == {"datos_invalidos": 0, "cronologia_ambigua": 4, "huecos": 3}


def test_excluye_pares_que_tocan_ids_repetidos_o_numeros_invalidos():
    datos = historial([1, 2, 2, 3, 4, 5, 6], ["00", "09", "19", "20", "22", None, "91"])
    modelo = entrenar_markov(preparar_secuencia(datos))

    assert modelo.muestra == 1
    assert modelo.conteos[20, 22] == 1
    assert modelo.exclusiones == {"datos_invalidos": 2, "cronologia_ambigua": 3, "huecos": 0}
    assert modelo.apariciones[9] == modelo.apariciones[19] == 0


@pytest.mark.parametrize("cantidad", [3, 5, 10])
def test_respaldo_y_ranking_para_un_numero_sin_transiciones(cantidad):
    modelo = entrenar_markov(preparar_secuencia(historial([1, 2], ["09", "00"])), 0, "bayesiana")
    ranking = modelo.ranking("00", cantidad)

    assert len(ranking) == cantidad
    assert list(ranking["Número"][:2]) == ["00", "09"]
    assert ranking["Conteo"].eq(0).all()
    assert ranking["Frecuencia observada (%)"].isna().all()
    np.testing.assert_allclose(modelo.probabilidades[0], modelo.previa)
    assert modelo.previa[9] == pytest.approx(2 / 102)


@pytest.mark.parametrize("intensidad", [0, 10, 300, np.finfo(float).max])
@pytest.mark.parametrize("previa", ["uniforme", "bayesiana"])
def test_probabilidades_normalizadas_y_suavizado(intensidad, previa):
    modelo = entrenar_markov(preparar_secuencia(historial([1, 2], ["00", "09"])), intensidad, previa)
    prob = modelo.probabilidades

    np.testing.assert_allclose(prob.sum(axis=1), 1.0)
    assert np.isfinite(prob).all() and (prob >= 0).all()
    assert prob[0, 9] == pytest.approx((1 + intensidad * modelo.previa[9]) / (1 + intensidad))


def test_historial_vacio_y_suavizado_invalido():
    secuencia = preparar_secuencia(historial([], []))
    modelo = entrenar_markov(secuencia, 0, "bayesiana")
    assert modelo.muestra == 0
    np.testing.assert_allclose(modelo.probabilidades, 0.01)
    for intensidad in (-1, np.nan, np.inf):
        with pytest.raises(ValueError, match="intensidad"):
            entrenar_markov(secuencia, intensidad)
    with pytest.raises(ValueError, match="previa"):
        entrenar_markov(secuencia, previa="inválida")
    with pytest.raises(ValueError, match="al menos un resultado"):
        generar_prediccion(secuencia.datos, modelo_nombre="Markov")


def test_predictor_markov_siguiente_sorteo_sin_fecha():
    datos = historial([3, 2, 1], ["00", "09", "00"], ["12:58", "12:44", "12:26"])
    resultado = generar_prediccion(datos, modelo_nombre="Markov", cantidad=3)

    assert resultado["sorteo_origen"] == 3
    assert resultado["numero_origen"] == "00"
    assert resultado["fecha_objetivo"] is resultado["hora_objetivo"] is None
    assert resultado["transiciones_origen"] == 1
    assert resultado["transiciones_totales"] == 2
    assert resultado["ranking"].iloc[0]["Número"] == "09"
    assert resultado["ranking"].iloc[0]["Frecuencia observada (%)"] == 100
    with pytest.raises(ValueError, match="sin asignarle fecha ni hora"):
        generar_prediccion(datos, "2030-01-01", "12:00", modelo_nombre="Markov")


def test_predictor_markov_ultimas_filas_insuficientes_o_ambiguas():
    datos = historial([1, 2], ["00", "09"], ["12:00", "12:00"])
    with pytest.raises(ValueError, match="estado inicial inequívoco"):
        generar_prediccion(datos, modelo_nombre="Markov")
    resultado = generar_prediccion(datos.iloc[:1], modelo_nombre="Markov")
    assert resultado["transiciones_origen"] == 0
    np.testing.assert_allclose(resultado["probabilidades"], 0.01)
