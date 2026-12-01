
import numpy as np


def evaluar_probabilidades(probabilidades, resultados):
    """
    Evalúa distribuciones de probabilidad
    para los números del 00 al 99.

    Métricas:
    - Log loss
    - Aciertos y porcentajes Top 3, 5 y 10
    - Empates en cada límite y tasa de aciertos sin esos sorteos
    - Probabilidad máxima
    - Cantidad de sorteos evaluados
    """

    # 1. Convertir los datos a arrays.
    probabilidades = np.asarray(
        probabilidades,
        dtype=float,
    )

    resultados = np.asarray(
        resultados,
        dtype=int,
    )

    # 2. Validar dimensiones.
    if probabilidades.ndim != 2:
        raise ValueError(
            "Las probabilidades deben tener dos dimensiones."
        )

    if probabilidades.shape != (len(resultados), 100):
        raise ValueError(
            "Se esperan 100 probabilidades por sorteo."
        )

    if len(resultados) == 0:
        raise ValueError(
            "No hay sorteos para evaluar."
        )

    if resultados.ndim != 1:
        raise ValueError(
            "Los resultados deben tener una dimensión."
        )

    # 3. Validar resultados.
    if not np.all(
        (resultados >= 0) & (resultados <= 99)
    ):
        raise ValueError(
            "Hay resultados fuera del rango 00-99."
        )

    # 4. Validar probabilidades.
    if not np.all(np.isfinite(probabilidades)):
        raise ValueError(
            "Hay probabilidades no finitas."
        )

    if np.any(
        (probabilidades < 0) | (probabilidades > 1)
    ):
        raise ValueError(
            "Las probabilidades deben estar entre 0 y 1."
        )

    if not np.allclose(
        probabilidades.sum(axis=1),
        1.0,
        rtol=0,
        atol=1e-8,
    ):
        raise ValueError(
            "Las probabilidades no suman 1."
        )

    # 5. Calcular log loss.
    indices = np.arange(len(resultados))

    probabilidades_reales = probabilidades[
        indices,
        resultados,
    ]

    # Una probabilidad cero para el ganador
    # produce una pérdida infinita.
    with np.errstate(divide="ignore"):
        perdidas = -np.log(
            probabilidades_reales
        )

    log_loss = float(perdidas.mean())

    # Un empate exacto se ordena por número ascendente, como en el predictor.
    ranking = np.argsort(-probabilidades, axis=1, kind="stable")
    ordenadas = np.take_along_axis(probabilidades, ranking[:, :11], axis=1)
    metricas = {
        "log_loss": log_loss,
        "probabilidad_maxima": float(probabilidades.max() * 100),
        "sorteos": len(resultados),
    }
    for cantidad in (3, 5, 10):
        aciertos = (ranking[:, :cantidad] == resultados[:, None]).any(axis=1)
        empates = np.isclose(
            ordenadas[:, cantidad - 1], ordenadas[:, cantidad], rtol=1e-9, atol=1e-12,
        )
        sin_empates = ~empates
        metricas[f"top_{cantidad}"] = float(aciertos.mean() * 100)
        metricas[f"aciertos_top_{cantidad}"] = int(aciertos.sum())
        metricas[f"empates_top_{cantidad}"] = int(empates.sum())
        metricas[f"top_{cantidad}_sin_empates"] = (
            float(aciertos[sin_empates].mean() * 100) if sin_empates.any() else None
        )
    return metricas
