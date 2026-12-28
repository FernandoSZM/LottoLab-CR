import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from src.runtime import exigir_local
from src.prediction.backtest_metrics import resumir_backtesting
from src.prediction.backtesting import ResultadoBacktest, TIPO_SIMULACION


DIRECTORIO_BACKTESTING = Path(__file__).resolve().parents[2] / "results" / "backtesting"
COLUMNAS_PROBABILIDAD = [f"p_{n:02d}" for n in range(100)]


def guardar_backtesting(resultado, directorio=DIRECTORIO_BACKTESTING):
    exigir_local()
    directorio = Path(directorio)
    directorio.mkdir(parents=True, exist_ok=True)
    destino = directorio / resultado.metadatos["ejecucion"]
    if destino.exists():
        raise FileExistsError(f"Ya existe la ejecución {destino.name}.")
    with TemporaryDirectory(dir=directorio) as temporal:
        carpeta = Path(temporal) / "ejecucion"
        carpeta.mkdir()
        probabilidades = pd.DataFrame(resultado.probabilidades, columns=COLUMNAS_PROBABILIDAD)
        historial = resultado.historial
        pd.concat([historial.reset_index(drop=True), probabilidades], axis=1).to_parquet(
            carpeta / "predicciones.parquet", index=False, compression="zstd",
        )
        resultado.exclusiones.to_parquet(carpeta / "exclusiones.parquet", index=False, compression="zstd")
        (carpeta / "metadatos.json").write_text(
            json.dumps(resultado.metadatos, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        resumir_backtesting(historial).to_csv(carpeta / "resumen.csv", index=False)
        if not historial.empty:
            grupos = historial.assign(
                anio=historial["fecha"].dt.year, horario=historial["hora"].str[:5],
            )
            resumir_backtesting(grupos, por=("anio",)).to_csv(carpeta / "por_anio.csv", index=False)
            resumir_backtesting(grupos, por=("horario",)).to_csv(carpeta / "por_horario.csv", index=False)
        carpeta.rename(destino)
    return destino


def cargar_backtesting(carpeta):
    carpeta = Path(carpeta)
    metadatos = json.loads((carpeta / "metadatos.json").read_text(encoding="utf-8"))
    if metadatos["tipo"] != TIPO_SIMULACION or metadatos["version"] != 1:
        raise ValueError("La ejecución no corresponde al formato retrospectivo compatible.")
    detalle = pd.read_parquet(carpeta / "predicciones.parquet")
    return ResultadoBacktest(
        detalle.drop(columns=COLUMNAS_PROBABILIDAD),
        detalle[COLUMNAS_PROBABILIDAD].to_numpy(dtype=np.float64),
        pd.read_parquet(carpeta / "exclusiones.parquet"), metadatos,
    )
