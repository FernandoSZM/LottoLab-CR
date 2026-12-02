from itertools import product

import numpy as np
import pandas as pd

from src.prediction.bayesian import ModeloBayesiano
from src.prediction.configuration import PARAMETROS_PREDICTOR
from src.prediction.features import crear_caracteristicas
from src.prediction.markov import (
    CONFIGURACION_MARKOV, entrenar_markov, objetivos_con_predecesores, preparar_secuencia,
)
from src.prediction.metrics import evaluar_probabilidades
from src.prediction.ml_model import entrenar_modelo_ml, obtener_probabilidades
from src.prediction.tree_model import entrenar_modelo_arboles, obtener_probabilidades_arboles


INTENSIDADES_MARKOV = (10, 30, 100, 300)
PREVIAS_MARKOV = ("uniforme", "bayesiana")


def _preparar_bloques(entrenamiento, evaluaciones):
    bloques = [preparar_secuencia(bloque) for bloque in (entrenamiento, *evaluaciones)]
    if any(bloque.datos.empty or not bloque.filas_validas.all() for bloque in bloques):
        raise ValueError("Cada bloque debe contener sorteos con ID, fecha, hora y número válidos.")
    if any(
        anterior.instantes.iat[-1] >= posterior.instantes.iat[0]
        for anterior, posterior in zip(bloques, bloques[1:])
    ):
        raise ValueError("Los bloques deben ser cronológicos y sus horarios no pueden solaparse.")
    secuencia = preparar_secuencia(pd.concat([bloque.datos for bloque in bloques], ignore_index=True), causal=True)
    return bloques[0], secuencia


def _elegibles(secuencia):
    """Un objetivo común tiene tres predecesores consecutivos verificables."""
    return objetivos_con_predecesores(secuencia, 3)


def seleccionar_suavizado_markov(entrenamiento, validacion):
    train, secuencia = _preparar_bloques(entrenamiento, (validacion,))
    inicio = len(train.datos)
    indices = np.flatnonzero(_elegibles(secuencia)[inicio:]) + inicio
    if not len(indices):
        raise ValueError("No hay sorteos evaluables para seleccionar el suavizado.")
    estados = secuencia.numeros[indices - 1]
    reales = secuencia.numeros[indices]
    resultados = []
    for intensidad, previa in product(INTENSIDADES_MARKOV, PREVIAS_MARKOV):
        modelo = entrenar_markov(train, intensidad, previa)
        log_loss = -np.log(modelo.probabilidades[estados, reales]).mean()
        resultados.append({"intensidad": intensidad, "previa": previa, "log_loss": log_loss})
    tabla = pd.DataFrame(resultados).sort_values("log_loss", kind="stable", ignore_index=True)
    return (int(tabla.at[0, "intensidad"]), tabla.at[0, "previa"]), tabla


def _predecir_modelos(train, secuencia, indices, suavizado, c_logistica):
    datos_train = train.datos
    entrenamiento_ml = crear_caracteristicas(train, secuencia_ordenada=True).loc[_elegibles(train)]
    if entrenamiento_ml["numero"].nunique() < 2:
        raise ValueError("El entrenamiento requiere al menos dos clases en sorteos evaluables.")
    # Las características de evaluación solo desplazan resultados hacia delante.
    objetivos_ml = crear_caracteristicas(secuencia, secuencia_ordenada=True).iloc[indices]

    bayesiano = ModeloBayesiano(alpha=1.0)
    bayesiano.actualizar(datos_train.loc[~train.ids_repetidos, "numero"])
    logistica = entrenar_modelo_ml(entrenamiento_ml, c=c_logistica)
    arboles = entrenar_modelo_arboles(entrenamiento_ml)
    markov = entrenar_markov(train, *suavizado)
    return {
        "Uniforme": np.full((len(indices), 100), 0.01),
        "Bayesiano": np.tile(bayesiano.probabilidades().to_numpy(dtype=float), (len(indices), 1)),
        "Regresión logística": obtener_probabilidades(logistica, objetivos_ml),
        "Árboles potenciados": obtener_probabilidades_arboles(arboles, objetivos_ml),
        "Markov": markov.probabilidades[secuencia.numeros[indices - 1]],
    }


def comparar_periodos(
    entrenamiento, periodos, *, suavizado=CONFIGURACION_MARKOV, c_logistica=PARAMETROS_PREDICTOR.c_logistica,
):
    """Ajuste estático y predicciones a un paso sobre el mismo conjunto de objetivos."""
    if not periodos:
        raise ValueError("Se requiere al menos un período de evaluación.")
    train, secuencia = _preparar_bloques(entrenamiento, periodos.values())
    inicio = len(train.datos)
    elegibles = _elegibles(secuencia)
    indices = np.flatnonzero(elegibles[inicio:]) + inicio
    if not len(indices):
        raise ValueError("No hay sorteos evaluables en el intervalo posterior al entrenamiento.")

    probabilidades = _predecir_modelos(train, secuencia, indices, suavizado, c_logistica)
    resultados = []
    for nombre, periodo in periodos.items():
        fin = inicio + len(periodo)
        seleccion = (indices >= inicio) & (indices < fin)
        if not seleccion.any():
            raise ValueError(f"El período {nombre} no contiene sorteos evaluables.")
        reales = secuencia.numeros[indices[seleccion]]
        candidatos = secuencia.datos["sorteo"].iloc[inicio:fin]
        for modelo, estimaciones in probabilidades.items():
            resultados.append({
                "periodo": nombre,
                "modelo": modelo,
                **evaluar_probabilidades(estimaciones[seleccion], reales),
                "sorteos_excluidos": len(periodo) - len(reales),
                "primer_sorteo_periodo": int(candidatos.iloc[0]),
                "ultimo_sorteo_periodo": int(candidatos.iloc[-1]),
            })
        inicio = fin
    return pd.DataFrame(resultados).sort_values("log_loss", kind="stable", ignore_index=True)


def comparar_modelos(
    entrenamiento, validacion, c_logistica=PARAMETROS_PREDICTOR.c_logistica, *, suavizado=CONFIGURACION_MARKOV,
):
    return comparar_periodos(
        entrenamiento, {"Validación": validacion}, suavizado=suavizado, c_logistica=c_logistica,
    ).drop(columns=["periodo", "sorteos_excluidos", "primer_sorteo_periodo", "ultimo_sorteo_periodo"])
