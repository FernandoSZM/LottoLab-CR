import numpy as np
import pandas as pd


TOPS = (1, 3, 5, 10)
NUMEROS = np.array([f"{numero:02d}" for numero in range(100)])


def detallar_predicciones(probabilidades, ganadores):
    p = np.asarray(probabilidades, dtype=float)
    y = np.asarray(ganadores, dtype=int)
    if (
        y.ndim != 1 or p.shape != (len(y), 100) or not np.isfinite(p).all() or (p < 0).any()
        or not np.allclose(p.sum(axis=1), 1, rtol=0, atol=1e-8)
        or (y < 0).any() or (y > 99).any()
    ):
        raise ValueError("Se requieren distribuciones válidas y ganadores entre 00 y 99.")
    orden = np.argsort(-p, axis=1, kind="stable")
    primeros = np.take_along_axis(p, orden[:, :11], axis=1)
    reales = p[np.arange(len(y)), y]
    mejores = (p > reales[:, None]).sum(axis=1)
    iguales = (p == reales[:, None]).sum(axis=1)
    posicion = mejores + ((p == reales[:, None]) & (np.arange(100) < y[:, None])).sum(axis=1) + 1
    with np.errstate(divide="ignore"):
        detalle = {
            "posicion_ganador": posicion,
            "log_loss": -np.log(reales),
            "brier": np.maximum((p ** 2).sum(axis=1) - 2 * reales + 1, 0),
        }
    etiquetas = NUMEROS[orden[:, :10]]
    for k in TOPS:
        detalle[f"top_{k}"] = [" ".join(fila) for fila in etiquetas[:, :k]]
        detalle[f"acierto_top_{k}"] = posicion <= k
        detalle[f"empate_top_{k}"] = primeros[:, k - 1] == primeros[:, k]
        detalle[f"esperado_top_{k}"] = np.clip(k - mejores, 0, iguales) / iguales
    return pd.DataFrame(detalle)


def _intervalo_wilson(aciertos, total):
    """IC binomial descriptivo para aciertos binarios con desempate determinista."""
    tasa = aciertos / total
    z = 1.959963984540054
    denominador = 1 + z**2 / total
    centro = (tasa + z**2 / (2 * total)) / denominador
    margen = z * np.sqrt(tasa * (1 - tasa) / total + z**2 / (4 * total**2)) / denominador
    return max(0.0, centro - margen), min(1.0, centro + margen)


def _racha_maxima(valores, valor):
    limites = np.flatnonzero(np.diff(np.r_[False, valores == valor, False]))
    return int(np.max(limites[1::2] - limites[::2], initial=0))


def resumir_backtesting(historial, *, por=()):
    if historial.empty:
        return pd.DataFrame()
    historial = historial.sort_values(["fecha", "hora", "sorteo"])
    filas = []
    for claves, grupo in historial.groupby([*por, "estrategia"], sort=False):
        n = len(grupo)
        fila = {
            **dict(zip((*por, "estrategia"), claves)),
            "predicciones": n,
            "log_loss": grupo["log_loss"].mean(),
            "brier": grupo["brier"].mean(),
        }
        for k in TOPS:
            aciertos = grupo[f"acierto_top_{k}"].to_numpy(dtype=bool)
            total = int(aciertos.sum())
            inferior, superior = _intervalo_wilson(total, n)
            fila.update({
                f"aciertos_top_{k}": total, f"fallos_top_{k}": n - total,
                f"tasa_top_{k}": total / n, f"ic95_inf_top_{k}": inferior, f"ic95_sup_top_{k}": superior,
                f"empates_top_{k}": int(grupo[f"empate_top_{k}"].sum()),
                f"esperado_top_{k}": grupo[f"esperado_top_{k}"].mean(),
                f"racha_aciertos_top_{k}": _racha_maxima(aciertos, True),
                f"racha_fallos_top_{k}": _racha_maxima(aciertos, False),
            })
        filas.append(fila)
    resumen = pd.DataFrame(filas)
    metricas = ["log_loss", "brier", *(f"tasa_top_{k}" for k in TOPS), *(f"esperado_top_{k}" for k in TOPS)]
    referencia = resumen.loc[resumen["estrategia"] == "uniforme", [*por, *metricas]]
    if referencia.empty:
        referencia = pd.DataFrame(np.nan, index=resumen.index, columns=metricas)
    elif por:
        referencia = resumen[list(por)].merge(referencia, on=list(por), how="left", sort=False)[metricas]
    else:
        referencia = referencia.reindex([referencia.index[0]] * len(resumen)).reset_index(drop=True)
    for metrica in metricas:
        diferencia = resumen[metrica] - referencia[metrica]
        resumen[f"delta_{metrica}"] = diferencia
        resumen[f"relativa_{metrica}"] = diferencia / referencia[metrica].replace(0, np.nan)
    for k in TOPS:
        resumen[f"referencia_teorica_top_{k}"] = k / 100
        resumen[f"delta_tasa_vs_teorico_top_{k}"] = resumen[f"tasa_top_{k}"] - k / 100
        resumen[f"delta_esperado_vs_teorico_top_{k}"] = resumen[f"esperado_top_{k}"] - k / 100
    return resumen


def series_rendimiento(historial, *, top=5, ventana=250):
    if top not in TOPS or ventana < 1:
        raise ValueError("Elige un ranking y una ventana válidos.")
    serie = historial[[
        "estrategia", "fecha", "hora", "sorteo", f"acierto_top_{top}", f"esperado_top_{top}",
    ]].copy()
    serie = serie.sort_values(["fecha", "hora", "sorteo"], ignore_index=True)
    grupos = serie.groupby("estrategia", sort=False)
    for columna, sufijo in ((f"acierto_top_{top}", ""), (f"esperado_top_{top}", "_aleatoria")):
        serie[f"acumulada{sufijo}"] = grupos[columna].transform(lambda aciertos: aciertos.expanding().mean())
        serie[f"movil{sufijo}"] = grupos[columna].transform(lambda aciertos: aciertos.rolling(ventana).mean())
    return serie
