"""Estadísticos discretos y de series sobre posiciones previamente validadas."""

import numpy as np
from scipy import stats
from scipy.fft import irfft, next_fast_len, rfft
from scipy.special import xlogy


def ajustar_holm(p_values):
    """Conserva la posición de pruebas indisponibles y ajusta las restantes."""
    p = np.asarray(p_values, dtype=float)
    indices = np.flatnonzero(np.isfinite(p))
    orden = indices[np.argsort(p[indices], kind="stable")]
    ajustados = np.full_like(p, np.nan)
    ajustados[orden] = np.minimum(1, np.maximum.accumulate(p[orden] * np.arange(len(orden), 0, -1)))
    return ajustados


def p_permutacion(observado, nulos):
    """Incluye la observación en la cola superior de Monte Carlo."""
    tolerancia = 1e-12 * np.maximum(1, np.abs(observado))
    p = (1 + np.sum(nulos >= observado - tolerancia, axis=0)) / (len(nulos) + 1)
    return np.where(np.isfinite(observado) & np.isfinite(nulos).all(axis=0), p, np.nan)


def tabla(x, y, nx, ny):
    return np.bincount(x * ny + y, minlength=nx * ny).reshape(nx, ny)


def asociacion(conteos):
    """Devuelve Pearson, V de Cramér y grados de libertad de los márgenes ocupados."""
    n = conteos.sum()
    filas, columnas = conteos.sum(axis=1), conteos.sum(axis=0)
    r, c = np.count_nonzero(filas) - 1, np.count_nonzero(columnas) - 1
    if min(r, c) <= 0:
        return np.nan, np.nan, 0
    esperado = np.outer(filas, columnas) / n
    validos = esperado > 0
    chi2 = np.sum((conteos[validos] - esperado[validos]) ** 2 / esperado[validos])
    return float(chi2), float(np.sqrt(chi2 / (n * min(r, c)))), r * c


def entropia(conteos, *, miller_madow=False):
    n = conteos.sum(axis=-1)
    with np.errstate(divide="ignore", invalid="ignore"):
        h = np.log2(n) - xlogy(conteos, conteos).sum(axis=-1) / (n * np.log(2))
        if miller_madow:
            h += (np.count_nonzero(conteos, axis=-1) - 1) / (2 * n * np.log(2))
    return h


def informacion_mutua(conteos):
    h_destino = entropia(conteos.sum(axis=0))
    h_condicional = entropia(conteos.ravel()) - entropia(conteos.sum(axis=1))
    return h_destino - h_condicional, h_condicional


def distancia_js(a, b):
    """Distancia Jensen–Shannon base 2 sobre la última dimensión."""
    p = a / a.sum(axis=-1, keepdims=True)
    q = b / b.sum(axis=-1, keepdims=True)
    mezcla = (p + q) / 2
    kl = xlogy(p, p) + xlogy(q, q) - xlogy(p + q, mezcla)
    return np.sqrt(np.maximum(0, kl.sum(axis=-1) / (2 * np.log(2))))


def acf_segmentada(series, tramos, max_lag):
    """La ACF clásica, sumando solo productos separados por un mismo tramo."""
    n, dimensiones = series.shape
    centradas = series - series.mean(axis=0)
    total = np.sum(centradas ** 2, axis=0)
    productos = np.zeros((max_lag, dimensiones))
    pares = np.zeros(max_lag, dtype=int)
    for tramo in tramos:
        bloque = centradas[tramo]
        longitud = len(bloque)
        lags = min(max_lag, longitud - 1)
        if lags <= 0:
            continue
        fft = rfft(bloque, n=next_fast_len(2 * longitud - 1, real=True), axis=0)
        productos[:lags] += irfft(np.abs(fft) ** 2, n=next_fast_len(2 * longitud - 1, real=True), axis=0)[1:lags + 1]
        pares[:lags] += longitud - np.arange(1, lags + 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        acf = productos / total
    acf[pares == 0] = np.nan
    return acf, pares


def rachas_binarias(indicadores, tramos):
    """Suma R, E(R) y Var(R) de Wald–Wolfowitz condicionadas por tramo."""
    observadas = np.zeros(indicadores.shape[1], dtype=int)
    esperadas = np.zeros_like(observadas, dtype=float)
    varianza = np.zeros_like(esperadas)
    for tramo in tramos:
        bloque = indicadores[tramo]
        n = len(bloque)
        unos = bloque.sum(axis=0)
        cruces = 2 * unos * (n - unos)
        observadas += 1 + np.count_nonzero(bloque[1:] != bloque[:-1], axis=0)
        esperadas += 1 + cruces / n
        if n > 1:
            varianza += (cruces / n) * ((cruces - n) / n) / (n - 1)
    z = np.divide(observadas - esperadas, np.sqrt(varianza),
                  out=np.full_like(esperadas, np.nan), where=varianza > 0)
    minorias = np.minimum(indicadores.sum(axis=0), (~indicadores).sum(axis=0))
    p = np.where((minorias > 10) & (varianza >= 5), 2 * stats.norm.sf(abs(z)), np.nan)
    return observadas, esperadas, z, p
