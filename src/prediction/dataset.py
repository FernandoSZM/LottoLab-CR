
import pandas as pd


PRIMER_SORTEO_HISTORICO = 16907
FIN_ENTRENAMIENTO_HISTORICO = 20954
FIN_VALIDACION_HISTORICA = 21966
FIN_EVALUACION_RESERVADA = 23231


def dividir_periodos_comparacion(datos):
    """Fija la composición de los bloques del experimento histórico."""
    ids = pd.to_numeric(datos["sorteo"], errors="raise")
    historicos = ids[ids.between(PRIMER_SORTEO_HISTORICO, FIN_EVALUACION_RESERVADA)]
    esperados = range(PRIMER_SORTEO_HISTORICO, FIN_EVALUACION_RESERVADA + 1)
    if sorted(historicos) != list(esperados):
        raise ValueError("El historial debe incluir una vez cada sorteo de la comparación original.")

    entrenamiento = datos.loc[ids.between(PRIMER_SORTEO_HISTORICO, FIN_ENTRENAMIENTO_HISTORICO)]
    validacion = datos.loc[ids.between(FIN_ENTRENAMIENTO_HISTORICO + 1, FIN_VALIDACION_HISTORICA)]
    reservada = datos.loc[ids.between(FIN_VALIDACION_HISTORICA + 1, FIN_EVALUACION_RESERVADA)]
    posterior = datos.loc[ids > FIN_EVALUACION_RESERVADA]
    return entrenamiento, validacion, reservada, posterior


def dividir_datos_cronologicamente(df, proporcion=0.80):
    """
    Divide los sorteos en entrenamiento y evaluación,
    respetando el orden cronológico.
    """

    if not 0 < proporcion < 1:
        raise ValueError(
            "La proporción debe estar entre 0 y 1."
        )

    columnas = ["sorteo", "fecha", "hora", "numero"]

    if not set(columnas).issubset(df.columns):
        raise ValueError("Faltan columnas obligatorias.")

    datos = df[columnas].copy()

    datos = datos.sort_values(
        ["fecha", "hora", "sorteo"]
    ).reset_index(drop=True)

    if len(datos) < 2:
        raise ValueError(
            "Se necesitan al menos dos sorteos."
        )

    punto_corte = int(len(datos) * proporcion)

    punto_corte = max(
        1, min(punto_corte, len(datos) - 1)
    )

    entrenamiento = datos.iloc[:punto_corte].copy()
    evaluacion = datos.iloc[punto_corte:].copy()

    return entrenamiento, evaluacion
