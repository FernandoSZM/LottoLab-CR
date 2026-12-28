"""Preparación fuera de línea, sin conexión a PostgreSQL ni a la JPS."""
import argparse
from pathlib import Path
from random import Random

import pandas as pd

from src.prediction.markov import COLUMNAS_SORTEO
from src.runtime import exigir_local
from src.snapshot import RAIZ, exportar


def muestra():
    rng = Random(20261228)
    return pd.DataFrame({
        "sorteo": range(1, 901), "fecha": pd.date_range("2023-01-01", periods=900),
        "hora": "12:00:00", "numero": [rng.randrange(100) for _ in range(900)],
    })


def main():
    parser = argparse.ArgumentParser()
    origen = parser.add_mutually_exclusive_group(required=True)
    origen.add_argument("--csv", type=Path)
    origen.add_argument("--sintetico", action="store_true")
    parser.add_argument("--procedencia")
    parser.add_argument("--salida", type=Path, default=RAIZ / "data/snapshots/historial.json")
    args = parser.parse_args()
    exigir_local()
    if args.sintetico:
        datos = muestra()
        fuente = "Muestra sintética de LottoLab CR · semilla 20261228"
    else:
        if not args.procedencia:
            parser.error("Indique --procedencia con una descripción pública.")
        datos = pd.read_csv(args.csv, usecols=COLUMNAS_SORTEO, dtype="string")
        fuente = args.procedencia
    exportar(datos, args.salida, procedencia=fuente, sintetico=args.sintetico)


if __name__ == "__main__":
    main()
