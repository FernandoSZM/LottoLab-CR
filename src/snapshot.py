"""Formato de intercambio de solo lectura. No incluye documentos ni campos libres de sorteos."""
import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pandas as pd

from src.prediction.markov import COLUMNAS_SORTEO, preparar_secuencia
from src.runtime import exigir_local

RAIZ = Path(__file__).resolve().parents[1]
MUESTRA = RAIZ / "dashboard" / "fixtures" / "sintetico.json"
MAX_FILAS = 25000


def _normalizar(datos):
    if not 0 < len(datos) <= MAX_FILAS:
        raise ValueError("Tamaño de historial no admitido.")
    secuencia = preparar_secuencia(datos)
    if not secuencia.filas_validas.all() or secuencia.ids_repetidos.any():
        raise ValueError("Hay resultados inválidos o identificadores duplicados.")
    tabla = secuencia.datos
    tabla["fecha"] = tabla["fecha"].dt.strftime("%Y-%m-%d")
    return tabla.values.tolist()


def _huella(contenido):
    serializado = json.dumps(contenido, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(serializado.encode()).hexdigest()


def por_mes(datos):
    grupos = datos.groupby(pd.to_datetime(datos["fecha"]).dt.strftime("%Y-%m"))["acierto_top_5"]
    return [[mes, int(len(grupo)), int(grupo.sum())] for mes, grupo in grupos]


def exportar(datos, destino, *, procedencia, sintetico=False):
    exigir_local()
    from src.prediction.backtesting import ConfiguracionBacktest, simular_backtesting

    filas = _normalizar(datos)
    if not procedencia.strip():
        raise ValueError("Falta la procedencia.")
    tabla = pd.DataFrame(filas, columns=COLUMNAS_SORTEO)
    config = ConfiguracionBacktest(estrategias=("markov",))
    historial = simular_backtesting(tabla, config).historial
    serie = por_mes(historial.loc[historial["estrategia"] == "markov"]) if not historial.empty else []
    contenido = {
        "version": 1, "procedencia": procedencia, "sintetico": sintetico,
        "corte": " ".join(filas[-1][1:3]), "cantidad": len(filas),
        "sorteos": filas, "simulacion_markov_top5": serie,
    }
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("x", encoding="utf-8", newline="\n") as archivo:
        json.dump(dict(contenido, sha256=_huella(contenido)), archivo, ensure_ascii=False, sort_keys=True)
        archivo.write("\n")


def leer_snapshot(contenido):
    paquete = json.loads(contenido)
    if not isinstance(paquete, dict):
        raise ValueError("Formato no reconocido.")
    firma = paquete.pop("sha256", None)
    if (firma != _huella(paquete)
            or paquete["version"] != 1 or type(paquete["sintetico"]) is not bool
            or not isinstance(paquete["procedencia"], str) or not paquete["procedencia"].strip()):
        raise ValueError("Versión, procedencia o huella inválida.")
    filas = paquete.pop("sorteos")
    if not isinstance(filas, list) or not 0 < len(filas) <= MAX_FILAS:
        raise ValueError("Historial vacío o demasiado grande.")
    tabla = pd.DataFrame(filas, columns=COLUMNAS_SORTEO)
    if (_normalizar(tabla) != filas or paquete["cantidad"] != len(filas)
            or paquete["corte"] != " ".join(filas[-1][1:3])):
        raise ValueError("Historial inconsistente.")
    ultimo_mes, total = "", 0
    for mes, n, aciertos in paquete["simulacion_markov_top5"]:
        if (type(n) is not int or type(aciertos) is not int or n < 1 or not 0 <= aciertos <= n
                or datetime.strptime(mes, "%Y-%m").strftime("%Y-%m") != mes
                or not filas[0][1][:7] <= mes <= filas[-1][1][:7] or mes <= ultimo_mes):
            raise ValueError("Informe mensual inválido.")
        ultimo_mes, total = mes, total + n
    if total > max(len(filas) - 500, 0):
        raise ValueError("Demasiadas evaluaciones en el informe.")
    return tabla, paquete
