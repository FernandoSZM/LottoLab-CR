from dataclasses import dataclass

import numpy as np
import pandas as pd

from src.prediction.configuration import PARAMETROS_PREDICTOR


NUMEROS = tuple(f"{numero:02d}" for numero in range(100))
CONFIGURACION_MARKOV = (PARAMETROS_PREDICTOR.intensidad_markov, "uniforme")
COLUMNAS_SORTEO = ["sorteo", "fecha", "hora", "numero"]


@dataclass(frozen=True)
class SecuenciaSorteos:
    datos: pd.DataFrame
    instantes: pd.Series
    numeros: np.ndarray
    filas_validas: np.ndarray
    ids_repetidos: np.ndarray
    ambiguas: np.ndarray
    inversiones: np.ndarray
    transiciones_validas: np.ndarray
    exclusiones: dict[str, int]


def _id_entero(valor):
    if isinstance(valor, (float, np.floating)) and 0 < valor < 2**53 and valor.is_integer():
        return int(valor)
    texto = str(valor).strip()
    if len(texto) <= 19 and texto.isascii() and texto.isdecimal():
        numero = int(texto)
        if 0 < numero <= np.iinfo(np.int64).max:
            return numero
    return None


def preparar_secuencia(historial, *, causal=False):
    """Valida pares por destino. En modo causal, un instante se resuelve como bloque."""
    if not set(COLUMNAS_SORTEO).issubset(historial.columns):
        raise ValueError("El historial no contiene las columnas de sorteos.")
    datos = historial[COLUMNAS_SORTEO].copy()
    datos["sorteo"] = pd.array([_id_entero(valor) for valor in datos["sorteo"]], dtype="Int64")
    datos["fecha"] = pd.to_datetime(datos["fecha"], format="ISO8601", errors="coerce").dt.normalize()

    horas = datos["hora"].astype("string").str.strip()
    formato_hora = r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,9})?)?"
    horas = horas.where(horas.str.fullmatch(formato_hora))
    datos["hora"] = horas.mask(horas.str.len() == 5, horas + ":00")
    datos["instante"] = datos["fecha"] + pd.to_timedelta(datos["hora"])

    numeros = datos["numero"].astype("string").str.strip()
    datos["numero"] = numeros.where(numeros.str.fullmatch(r"[0-9]{1,2}")).str.zfill(2)
    datos = datos.sort_values(["instante", "sorteo", "numero"]).reset_index(drop=True)
    instantes = datos.pop("instante")
    ids = datos["sorteo"].to_numpy(dtype=np.int64, na_value=0)
    numeros = datos["numero"].fillna("-1").to_numpy(dtype=np.int64)
    filas_validas = (ids > 0) & (numeros >= 0) & instantes.notna().to_numpy()
    ids_repetidos = datos["sorteo"].duplicated(keep="first" if causal else False).to_numpy() & (ids > 0)
    ambiguas = ids_repetidos | (instantes.duplicated(keep=False) & instantes.notna()).to_numpy()
    inversiones = np.zeros(len(ids), dtype=bool)
    inversiones[1:] = (ids[1:] > 0) & (ids[1:] < np.maximum.accumulate(ids[:-1]))

    invalidas = ~(filas_validas[:-1] & filas_validas[1:])
    diferencia = ids[1:] - ids[:-1]
    if causal:
        ambiguas |= inversiones
    pares_ambiguos = ~invalidas & (ambiguas[:-1] | ambiguas[1:] | (diferencia <= 0))
    huecos = ~(invalidas | pares_ambiguos) & (diferencia > 1)
    transiciones = np.zeros(len(datos), dtype=bool)
    transiciones[1:] = ~(invalidas | pares_ambiguos | huecos)
    return SecuenciaSorteos(
        datos, instantes, numeros, filas_validas, ids_repetidos, ambiguas, inversiones, transiciones,
        {"datos_invalidos": int(invalidas.sum()), "cronologia_ambigua": int(pares_ambiguos.sum()),
         "huecos": int(huecos.sum())},
    )


def objetivos_con_predecesores(secuencia, cantidad):
    """Indica objetivos con la cantidad solicitada de transiciones consecutivas."""
    if cantidad < 0:
        raise ValueError("La cantidad de predecesores debe ser no negativa.")
    transiciones = secuencia.transiciones_validas
    if cantidad == 0:
        return secuencia.filas_validas & ~secuencia.ambiguas
    elegibles = np.zeros(len(transiciones), dtype=bool)
    if len(transiciones) > cantidad:
        elegibles[cantidad:] = np.logical_and.reduce([
            transiciones[offset:len(transiciones) - cantidad + offset]
            for offset in range(1, cantidad + 1)
        ])
    return elegibles


def suavizar_transiciones(conteos, intensidad, previa):
    totales = conteos.sum(axis=-1, keepdims=True)
    probabilidades = np.broadcast_to(previa, conteos.shape).copy()
    np.divide(
        conteos + intensidad * previa, totales + intensidad,
        out=probabilidades, where=totales > 0,
    )
    return probabilidades


@dataclass(frozen=True)
class ModeloMarkov:
    conteos: np.ndarray
    probabilidades: np.ndarray
    apariciones: np.ndarray
    previa: np.ndarray
    exclusiones: dict[str, int]

    @property
    def muestra(self):
        return int(self.conteos.sum())

    def ranking(self, origen, cantidad=5):
        if cantidad not in (3, 5, 10):
            raise ValueError("La cantidad debe ser 3, 5 o 10.")
        numero = str(origen).zfill(2)
        if numero not in NUMEROS:
            raise ValueError("El número de origen debe estar entre 00 y 99.")
        indice = int(numero)
        conteos = self.conteos[indice]
        probabilidades = self.probabilidades[indice]
        total = conteos.sum()
        mejores = np.argsort(-probabilidades, kind="stable")[:cantidad]
        return pd.DataFrame({
            "Número": [NUMEROS[i] for i in mejores],
            "Conteo": conteos[mejores],
            "Frecuencia observada (%)": conteos[mejores] * 100 / total if total else np.nan,
            "Probabilidad estimada (%)": probabilidades[mejores] * 100,
        })


def entrenar_markov(secuencia, intensidad=CONFIGURACION_MARKOV[0], previa=CONFIGURACION_MARKOV[1]):
    """Ajusta (conteo + intensidad × previa) / (total de fila + intensidad)."""
    if not np.isfinite(intensidad) or intensidad < 0:
        raise ValueError("La intensidad debe ser finita y no negativa.")
    if previa not in ("uniforme", "bayesiana"):
        raise ValueError("La distribución previa debe ser uniforme o bayesiana.")
    destinos = np.flatnonzero(secuencia.transiciones_validas)
    numeros = secuencia.numeros
    pares = numeros[destinos - 1] * 100 + numeros[destinos]
    conteos = np.bincount(pares, minlength=10_000).reshape(100, 100)
    observados = secuencia.filas_validas & ~secuencia.ids_repetidos
    apariciones = np.bincount(numeros[observados], minlength=100)
    distribucion = np.full(100, 0.01)
    if previa == "bayesiana":
        distribucion = (apariciones + 1) / (apariciones.sum() + 100)

    probabilidades = suavizar_transiciones(conteos, intensidad, distribucion)
    return ModeloMarkov(conteos, probabilidades, apariciones, distribucion, secuencia.exclusiones)
