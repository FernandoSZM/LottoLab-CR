from dataclasses import dataclass

import numpy as np
import pandas as pd


NUMEROS = tuple(f"{numero:02d}" for numero in range(100))
CONFIGURACION_MARKOV = (300, "uniforme")
COLUMNAS_SORTEO = ["sorteo", "fecha", "hora", "numero"]


@dataclass(frozen=True)
class SecuenciaSorteos:
    datos: pd.DataFrame
    instantes: pd.Series
    numeros: np.ndarray
    filas_validas: np.ndarray
    ids_repetidos: np.ndarray
    ambiguas: np.ndarray
    transiciones_validas: np.ndarray
    exclusiones: dict[str, int]


def _id_entero(valor):
    texto = str(valor).strip()
    if len(texto) <= 19 and texto.isascii() and texto.isdecimal():
        numero = int(texto)
        if 0 < numero <= np.iinfo(np.int64).max:
            return numero
    return None


def preparar_secuencia(historial):
    """Conserva las filas inválidas y valida los pares adyacentes por destino."""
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
    datos = datos.sort_values(["instante", "sorteo"]).reset_index(drop=True)
    instantes = datos.pop("instante")
    ids = datos["sorteo"].to_numpy(dtype=np.int64, na_value=0)
    numeros = datos["numero"].fillna("-1").to_numpy(dtype=np.int64)
    filas_validas = (ids > 0) & (numeros >= 0) & instantes.notna().to_numpy()
    ids_repetidos = datos["sorteo"].duplicated(keep=False).to_numpy() & (ids > 0)
    ambiguas = ids_repetidos | (instantes.duplicated(keep=False) & instantes.notna()).to_numpy()

    invalidas = ~(filas_validas[:-1] & filas_validas[1:])
    diferencia = ids[1:] - ids[:-1]
    pares_ambiguos = ~invalidas & (ambiguas[:-1] | ambiguas[1:] | (diferencia <= 0))
    huecos = ~(invalidas | pares_ambiguos) & (diferencia > 1)
    transiciones = np.zeros(len(datos), dtype=bool)
    transiciones[1:] = ~(invalidas | pares_ambiguos | huecos)
    return SecuenciaSorteos(
        datos, instantes, numeros, filas_validas, ids_repetidos, ambiguas, transiciones,
        {"datos_invalidos": int(invalidas.sum()), "cronologia_ambigua": int(pares_ambiguos.sum()),
         "huecos": int(huecos.sum())},
    )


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

    totales = conteos.sum(axis=1, keepdims=True)
    probabilidades = np.broadcast_to(distribucion, conteos.shape).copy()
    np.divide(
        conteos + intensidad * distribucion, totales + intensidad,
        out=probabilidades, where=totales > 0,
    )
    return ModeloMarkov(conteos, probabilidades, apariciones, distribucion, secuencia.exclusiones)
