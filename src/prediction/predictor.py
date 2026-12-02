
import numpy as np
import pandas as pd

from src.prediction.bayesian import ModeloBayesiano
from src.prediction.configuration import PARAMETROS_PREDICTOR
from src.prediction.features import (
    crear_caracteristicas,
    crear_caracteristicas_futuras,
    validar_objetivo_futuro,
)
from src.prediction.markov import NUMEROS, entrenar_markov, preparar_secuencia
from src.prediction.ml_model import (
    entrenar_modelo_ml,
    obtener_probabilidades,
)
from src.prediction.tree_model import (
    entrenar_modelo_arboles,
    obtener_probabilidades_arboles,
)


MODELOS_DISPONIBLES = (
    "Bayesiano",
    "Regresión logística",
    "Árboles potenciados",
    "Uniforme",
    "Markov",
)


def _predecir_siguiente_markov(historial, cantidad):
    secuencia = preparar_secuencia(historial)
    datos = secuencia.datos
    if datos.empty:
        raise ValueError("Markov necesita al menos un resultado conocido.")
    ultimo = datos.iloc[-1]
    if (
        not secuencia.filas_validas[-1] or secuencia.ambiguas[-1]
        or ultimo["sorteo"] != datos["sorteo"].max()
    ):
        raise ValueError("El último sorteo no tiene un estado inicial inequívoco.")

    modelo = entrenar_markov(secuencia)
    origen = secuencia.numeros[-1]
    return {
        "modelo": "Markov",
        "fecha_objetivo": None,
        "hora_objetivo": None,
        "sorteo_origen": int(ultimo["sorteo"]),
        "numero_origen": NUMEROS[origen],
        "transiciones_origen": int(modelo.conteos[origen].sum()),
        "transiciones_totales": modelo.muestra,
        "sorteos_entrenamiento": len(datos),
        "probabilidades": modelo.probabilidades[origen],
        "ranking": modelo.ranking(origen, cantidad),
    }


def generar_prediccion(
    historial,
    fecha_objetivo=None,
    hora_objetivo=None,
    modelo_nombre="Regresión logística",
    cantidad=5,
):
    """
    Genera una distribución experimental para
    un sorteo posterior al historial disponible.

    No modifica la base de datos.
    """

    if modelo_nombre not in MODELOS_DISPONIBLES:
        raise ValueError("Modelo no reconocido.")

    if cantidad not in (3, 5, 10):
        raise ValueError(
            "El ranking debe contener 3, 5 o 10 números."
        )

    if modelo_nombre == "Markov":
        if fecha_objetivo is not None or hora_objetivo is not None:
            raise ValueError("Markov estima el siguiente sorteo del historial sin asignarle fecha ni hora.")
        return _predecir_siguiente_markov(historial, cantidad)

    if fecha_objetivo is None or hora_objetivo is None:
        raise ValueError("Selecciona la fecha y la hora del sorteo objetivo.")

    secuencia = preparar_secuencia(historial, causal=True)
    if modelo_nombre in ("Uniforme", "Bayesiano"):
        validar_objetivo_futuro(secuencia, fecha_objetivo, hora_objetivo)

    if modelo_nombre == "Uniforme":
        probabilidades = np.full(100, 0.01)

    elif modelo_nombre == "Bayesiano":
        modelo = ModeloBayesiano(alpha=1.0)
        modelo.actualizar(historial["numero"])

        probabilidades = (
            modelo.probabilidades()
            .to_numpy(dtype=float)
        )

    else:
        entrada = crear_caracteristicas_futuras(secuencia, fecha_objetivo, hora_objetivo)
        entrenamiento = crear_caracteristicas(secuencia)

        if modelo_nombre == "Regresión logística":
            modelo = entrenar_modelo_ml(
                entrenamiento,
                c=PARAMETROS_PREDICTOR.c_logistica,
            )
            probabilidades = obtener_probabilidades(
                modelo,
                entrada,
            )[0]

        else:
            modelo = entrenar_modelo_arboles(
                entrenamiento
            )
            probabilidades = (
                obtener_probabilidades_arboles(
                    modelo,
                    entrada,
                )[0]
            )

    probabilidades = np.asarray(
        probabilidades,
        dtype=float,
    )

    if probabilidades.shape != (100,):
        raise ValueError(
            "El modelo no devolvió 100 probabilidades."
        )

    if not np.all(np.isfinite(probabilidades)):
        raise ValueError(
            "El modelo devolvió probabilidades no finitas."
        )

    if np.any(probabilidades < 0):
        raise ValueError(
            "El modelo devolvió probabilidades negativas."
        )

    if not np.isclose(
        probabilidades.sum(),
        1.0,
        rtol=0,
        atol=1e-8,
    ):
        raise ValueError(
            "Las probabilidades no suman 1."
        )

    ranking = pd.DataFrame({
        "Número": [f"{n:02d}" for n in range(100)],
        "Probabilidad estimada (%)": probabilidades * 100,
    })

    ranking = ranking.sort_values(
        ["Probabilidad estimada (%)", "Número"],
        ascending=[False, True],
    ).head(cantidad).reset_index(drop=True)

    return {
        "modelo": modelo_nombre,
        "fecha_objetivo": str(
            pd.Timestamp(fecha_objetivo).date()
        ),
        "hora_objetivo": str(hora_objetivo)[:5],
        "sorteos_entrenamiento": len(historial),
        "probabilidades": probabilidades,
        "ranking": ranking,
    }
