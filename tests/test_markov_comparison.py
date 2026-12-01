import json
from hashlib import sha256

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits

from scripts.generar_comparacion import cargar_historial_local, generar_comparacion
from src.prediction import comparison
from src.prediction.dataset import dividir_periodos_comparacion
from src.prediction.markov import entrenar_markov
from src.prediction.metrics import evaluar_probabilidades
from src.prediction.predictor import MODELOS_DISPONIBLES, generar_prediccion


@pytest.fixture
def sorteos():
    return pd.DataFrame({
        "sorteo": np.arange(1, 71),
        "fecha": pd.date_range("2025-01-01", periods=70),
        "hora": "12:55",
        "numero": [f"{numero % 7:02d}" for numero in range(70)],
    })


def test_predicciones_a_un_paso_sin_ajustar_con_resultados_futuros(sorteos):
    entrenamiento = sorteos.iloc[:50]
    prueba = sorteos.iloc[50:].copy()

    def predicciones(datos):
        train, secuencia = comparison._preparar_bloques(entrenamiento, (datos,))
        indices = np.arange(50, 53)
        valores = comparison._predecir_modelos(train, secuencia, indices, (10, "uniforme"), 0.00001)
        matriz = entrenar_markov(train, 10).probabilidades
        return valores, matriz[secuencia.numeros[indices - 1]]

    with threadpool_limits(limits=2):
        normales, _ = predicciones(prueba)
        prueba.loc[50, "numero"] = "03"
        prueba.loc[60:, "numero"] = "99"
        cambiadas, esperadas = predicciones(prueba)

    assert set(normales) == set(MODELOS_DISPONIBLES)
    for modelo in normales:
        np.testing.assert_allclose(normales[modelo][0], cambiadas[modelo][0])
    np.testing.assert_allclose(cambiadas["Markov"], esperadas)
    assert not np.allclose(normales["Markov"][1], cambiadas["Markov"][1])


def test_validacion_cronologica_y_objetivos_comunes_despues_de_un_hueco(sorteos):
    entrenamiento = sorteos.iloc[:48]
    validacion = sorteos.iloc[49:59]
    posterior = sorteos.iloc[59:]
    parametros, cuadricula = comparison.seleccionar_suavizado_markov(entrenamiento, validacion)
    assert len(cuadricula) == 8
    assert parametros == (cuadricula.iloc[0]["intensidad"], cuadricula.iloc[0]["previa"])
    with threadpool_limits(limits=2):
        resultados = comparison.comparar_periodos(
            entrenamiento, {"Prueba": validacion, "Adicional": posterior}, suavizado=parametros,
        )

    assert set(resultados["modelo"]) == set(MODELOS_DISPONIBLES)
    assert set(resultados.loc[resultados["periodo"] == "Prueba", "sorteos"]) == {7}
    assert set(resultados.loc[resultados["periodo"] == "Prueba", "sorteos_excluidos"]) == {3}
    assert set(resultados.loc[resultados["periodo"] == "Adicional", "sorteos"]) == {11}
    assert resultados.loc[resultados["modelo"] == "Uniforme", "log_loss"].tolist() == pytest.approx(
        [np.log(100), np.log(100)],
    )
    with pytest.raises(ValueError, match="cronológicos"):
        comparison.seleccionar_suavizado_markov(validacion, entrenamiento)
    with pytest.raises(ValueError, match="sorteos evaluables"):
        comparison.seleccionar_suavizado_markov(entrenamiento, validacion.iloc[:2])


def test_preserva_el_bloque_reservado_al_anadir_sorteos():
    datos = pd.DataFrame({"sorteo": range(16907, 24224)}).sample(frac=1, random_state=42)
    train, validacion, reservada, adicional = dividir_periodos_comparacion(datos)
    historicos = datos.loc[datos["sorteo"] <= 23231]
    original = dividir_periodos_comparacion(historicos)

    assert [len(bloque) for bloque in (train, validacion, reservada, adicional)] == [4048, 1012, 1265, 992]
    pd.testing.assert_frame_equal(reservada, original[2])
    assert (reservada["sorteo"].min(), reservada["sorteo"].max()) == (21967, 23231)


@pytest.mark.parametrize("modelo", ["Regresión logística", "Árboles potenciados"])
def test_modelos_originales_siguen_admitiendo_fecha_y_hora(sorteos, modelo):
    with threadpool_limits(limits=2):
        resultado = generar_prediccion(sorteos, "2025-04-01", "12:55", modelo_nombre=modelo)
    assert resultado["fecha_objetivo"] == "2025-04-01"
    assert resultado["ranking"].shape == (5, 2)
    assert resultado["probabilidades"].sum() == pytest.approx(1.0)


def test_metricas_top_3_5_y_10_distinguen_el_corte_empatado():
    distribucion = np.zeros((2, 100))
    distribucion[0, :11] = np.arange(11, 0, -1) / 66
    distribucion[1, :] = 0.01
    metricas = evaluar_probabilidades(distribucion, [4, 2])

    assert [metricas[f"aciertos_top_{k}"] for k in (3, 5, 10)] == [1, 2, 2]
    assert [metricas[f"empates_top_{k}"] for k in (3, 5, 10)] == [1, 1, 1]
    assert [metricas[f"top_{k}_sin_empates"] for k in (3, 5, 10)] == [0, 100, 100]


def test_carga_local_verifica_hashes_y_concilia_duplicados(tmp_path):
    csv = tmp_path / "historial.csv"
    csv.write_text("sorteo,fecha,hora,numero\n1,2025-01-01,12:00,00\n", encoding="utf-8")
    cuerpo = json.dumps([{
        "dia": "2025-01-01",
        "manana": {"numeroSorteo": 1, "fecha": "2025-01-01T12:00:00", "numero": 0},
        "tarde": {"numeroSorteo": 2, "fecha": "2025-01-01T18:00:00", "numero": 9},
    }]).encode()
    nombre = f"20250101T210000Z_2025-01-01_2025-01-01_{sha256(cuerpo).hexdigest()}.json"
    archivo = tmp_path / nombre
    archivo.write_bytes(cuerpo)
    datos = cargar_historial_local(csv, tmp_path)
    assert datos["numero"].tolist() == ["00", "09"]
    archivo.write_bytes(cuerpo + b"\n")
    with pytest.raises(ValueError, match="SHA-256"):
        cargar_historial_local(csv, tmp_path)
    with pytest.raises(FileExistsError):
        generar_comparacion(salida=csv)
