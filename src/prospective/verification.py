"""Reproducción del protocolo v1 sin reutilizar Frecuencias ni la preparación del motor."""
import json
import platform
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import numpy as np

from src.prospective.engine import DEFINICION, EXPERIMENTO, PRIMER_SORTEO, ErrorProspectivo

RAIZ = Path(__file__).resolve().parents[2]
ARCHIVOS = (
    "src/prospective/calendar.py", "src/prospective/engine.py", "src/prospective/service.py",
    "src/prospective/verification.py", "src/prospective/transaction.py", "src/prospective/reviews.py", "src/data_validator.py",
    "src/prediction/frequencies.py", "src/prediction/markov.py", "src/prediction/configuration.py",
    "src/prediction/dataset.py", "src/prediction/backtest_metrics.py", "src/db_loader.py", "src/runtime.py", "src/jps_client.py",
    "scripts/predicciones_prospectivas.py", "sql/07_prospective_predictions.sql", "requirements.txt",
)


def manifiesto():
    return {
        "archivos": {ruta: sha256((RAIZ / ruta).read_bytes()).hexdigest() for ruta in ARCHIVOS},
        "python": platform.python_version(),
        "dependencias": {p: version(p) for p in ("numpy", "pandas", "psycopg", "requests", "tzdata")},
    }


def huella(objeto):
    return sha256(json.dumps(objeto, sort_keys=True, separators=(",", ":"), default=str,
                             allow_nan=False).encode()).hexdigest()


def verificar_lote(registros, lote, predicciones):
    if (lote["experiment_id"] != EXPERIMENTO or lote["manifest"] != manifiesto()
            or lote["code_sha256"] != huella(lote["manifest"])):
        raise ErrorProspectivo("El código del verificador difiere del lote.")
    ids = [r[0] for r in registros]
    tiempos = [(r[1], r[2]) for r in registros]
    repetidos = Counter(tiempos)
    if (ids != list(range(PRIMER_SORTEO, lote["last_draw_id"] + 1)) or tiempos != sorted(tiempos)
            or len(ids) < 1000 or any(repetidos[t] != 1 for t in tiempos[-1000:])):
        raise ErrorProspectivo("Historial incompleto o ambiguo durante la confirmación.")
    csv = "sorteo,fecha,hora,numero\n" + "".join(f"{i},{d},{t},{n}\n" for i, d, t, n in registros)
    limpios = [(i, int(n)) for i, d, t, n in registros if repetidos[d, t] == 1]
    if sha256(csv.encode()).hexdigest() != lote["history_sha256"] or len(limpios) != lote["history_count"]:
        raise ErrorProspectivo("No coincide la huella o el tamaño del historial.")
    if len(predicciones) != len(DEFINICION) or {p["strategy"] for p in predicciones} != set(DEFINICION):
        raise ErrorProspectivo("Lote incompleto o con estrategias distintas al protocolo.")
    nums = [n for _, n in limpios]
    pares = [(a, b) for (i, a), (j, b) in zip(limpios, limpios[1:]) if j == i + 1]
    for pred in predicciones:
        nombre = pred["strategy"]
        muestra = len(nums)
        if nombre == "uniforme":
            referencia = np.full(100, .01)
            muestra = 0
        elif nombre == "markov":
            muestra = len(pares)
            destinos = [b for a, b in pares if a == nums[-1]]
            referencia = (np.bincount(destinos, minlength=100) + 3) / (len(destinos) + 300)
        else:
            pesos = None
            if nombre.startswith("movil-"):
                muestra = int(nombre.split("-")[1])
            elif nombre == "exponencial":
                pesos = np.exp2(-np.arange(muestra - 1, -1, -1) / 250.)
            cuentas = np.bincount(nums[-muestra:], weights=pesos, minlength=100)
            referencia = (cuentas + 1) / (cuentas.sum() + 100)
        p = np.asarray(pred["probabilities"])
        if (p.shape != (100,) or not np.allclose(referencia, p, rtol=0, atol=1e-14)
                or pred["training_count"] != muestra
                or pred["top_10"] != sorted(range(100), key=lambda n: (-referencia[n], n))[:10]
                or pred["top_10"] != sorted(range(100), key=lambda n: (-p[n], n))[:10]
                or {"version": pred["model_version"], "configuracion": pred["configuration"]} != DEFINICION[nombre]):
            raise ErrorProspectivo(f"La estrategia {nombre} no reproduce el protocolo v1.")
    return huella({"lote": lote, "predicciones": sorted(predicciones, key=lambda p: p["strategy"])})
