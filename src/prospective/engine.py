from dataclasses import dataclass
from hashlib import sha256

import numpy as np

from src.prediction.configuration import PARAMETROS_PREDICTOR
from src.prediction.dataset import PRIMER_SORTEO_HISTORICO
from src.prediction.frequencies import RAPIDAS, VENTANAS, Frecuencias, parametros_rapidos
from src.prediction.markov import preparar_secuencia


EXPERIMENTO = "nuevos-tiempos-rapidas-v1"
PRIMER_SORTEO = PRIMER_SORTEO_HISTORICO
MIN_HISTORIAL = max(VENTANAS.values())
DEFINICION = {
    estrategia: {"version": "1", "configuracion": opciones}
    for estrategia, opciones in parametros_rapidos(PARAMETROS_PREDICTOR.intensidad_markov).items()
}


class ErrorProspectivo(ValueError):
    """El objetivo o el historial carecen de evidencia suficiente."""


@dataclass(frozen=True)
class Pronostico:
    estrategia: str
    version: str
    configuracion: dict
    muestra: int
    probabilidades: tuple[float, ...]
    top_10: tuple[int, ...]


@dataclass(frozen=True)
class Corte:
    ultimo_sorteo: int
    total: int
    huella: str
    pronosticos: tuple[Pronostico, ...]


def pronosticar_corte(historial, ultimo_sorteo):
    secuencia = preparar_secuencia(historial, causal=True)
    ids = secuencia.datos["sorteo"].to_numpy(dtype=np.int64, na_value=0)
    validos = secuencia.filas_validas & ~secuencia.ambiguas
    if (
        not validos.any() or not secuencia.filas_validas.all() or secuencia.ids_repetidos.any()
        or secuencia.inversiones.any() or ids[-1] != ultimo_sorteo or ids[0] != PRIMER_SORTEO
        or int(ultimo_sorteo) - int(ids[0]) + 1 != len(ids)
    ):
        raise ErrorProspectivo("El historial tiene huecos, datos inválidos o un último sorteo distinto al certificado.")
    if len(ids) < MIN_HISTORIAL or not secuencia.transiciones_validas[-MIN_HISTORIAL + 1:].all():
        raise ErrorProspectivo(f"Se requieren {MIN_HISTORIAL} sorteos consecutivos e inequívocos al cierre.")

    frecuencias = Frecuencias(RAPIDAS, PARAMETROS_PREDICTOR.intensidad_markov)
    numeros = secuencia.numeros
    for i in np.flatnonzero(validos):
        anterior = numeros[i - 1] if secuencia.transiciones_validas[i] else None
        frecuencias.incorporar(numeros[i], anterior)

    pronosticos = []
    for estrategia in RAPIDAS:
        p, muestra = frecuencias.predecir(estrategia, numeros[-1])
        ranking = np.argsort(-p, kind="stable")[:10]
        definicion = DEFINICION[estrategia]
        pronosticos.append(Pronostico(
            estrategia, definicion["version"], definicion["configuracion"], muestra,
            tuple(map(float, p)), tuple(map(int, ranking)),
        ))

    # Se conservan las filas descartadas en la huella porque determinan dónde se cortan las transiciones.
    csv = secuencia.datos.to_csv(index=False, lineterminator="\n", date_format="%Y-%m-%d")
    return Corte(int(ids[-1]), int(validos.sum()), sha256(csv.encode()).hexdigest(), tuple(pronosticos))
