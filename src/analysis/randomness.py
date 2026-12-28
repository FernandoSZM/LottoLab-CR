"""Laboratorio retrospectivo de uniformidad, independencia y estabilidad temporal."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib.metadata import version
from time import perf_counter

import numpy as np
import pandas as pd
from scipy import signal, stats

from src.runtime import exigir_local
from src.analysis.randomness_stats import (
    acf_segmentada, ajustar_holm, asociacion, distancia_js, entropia, informacion_mutua,
    p_permutacion, rachas_binarias, tabla,
)
from src.prediction.markov import preparar_secuencia


CODIFICACIONES = {"numero": 100, "decena": 10, "terminacion": 10}
RETARDOS_IM = (1, 2, 3, 5, 7, 10, 15, 20, 30, 45, 60)
RETARDOS_LJUNG_BOX = (10, 30, 60)
VENTANAS = (100, 250, 500, 1000)
TRANSICIONES = (("decena", "decena"), ("terminacion", "terminacion"),
                ("decena", "terminacion"), ("terminacion", "decena"))
HORARIOS = ("Mediodía", "Tarde", "Noche")
DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
FAMILIAS = {
    "entropia": ("Uniformidad", "Entropía de Shannon"),
    "acf": ("Independencia", "Autocorrelación por retardo"),
    "ljung_box": ("Independencia", "Ljung–Box"),
    "informacion_mutua": ("Independencia", "Información mutua por retardo"),
    "rachas": ("Independencia", "Rachas de Wald–Wolfowitz"),
    "transiciones": ("Independencia", "Transiciones agrupadas"),
    "cambio_anual": ("Estabilidad temporal", "Distribución por año"),
    "calendario": ("Estabilidad temporal", "Día de la semana y horario"),
    "ventanas": ("Estabilidad temporal", "Búsqueda de cambios con Jensen–Shannon"),
    "espectro": ("Periodicidad exploratoria", "Periodograma"),
}


@dataclass(frozen=True)
class ConfiguracionAzar:
    permutaciones: int = 1999
    semilla: int = 20261202
    max_retardo: int = 60
    alpha: float = 0.05

    def __post_init__(self):
        if self.permutaciones < 1 or self.semilla < 0:
            raise ValueError("Se requiere al menos una permutación y una semilla no negativa.")
        if not 1 <= self.max_retardo <= 60 or not 0 < self.alpha < 1:
            raise ValueError("El retardo máximo debe estar entre 1 y 60 y alpha entre 0 y 1.")


@dataclass
class ResultadoAzar:
    metadatos: dict
    pruebas: pd.DataFrame
    ventanas: pd.DataFrame
    transiciones: pd.DataFrame
    calendario: pd.DataFrame
    espectro: pd.DataFrame


@dataclass(frozen=True)
class _Muestra:
    numeros: np.ndarray
    instantes: pd.Series
    sorteos: np.ndarray
    cortes: np.ndarray

    @property
    def tramos(self):
        return [slice(a, b) for a, b in zip(self.cortes[:-1], self.cortes[1:])]

    def recortar(self, inicio, fin):
        interiores = self.cortes[(self.cortes > inicio) & (self.cortes < fin)]
        return _Muestra(
            self.numeros[inicio:fin], self.instantes.iloc[inicio:fin].reset_index(drop=True),
            self.sorteos[inicio:fin], np.r_[inicio, interiores, fin] - inicio,
        )


def _codificar(numeros):
    return {"numero": numeros, "decena": numeros // 10, "terminacion": numeros % 10}


def _fila(familia, variable, contraste, n, efecto, unidad, estadistico, p, **detalle):
    hipotesis, tecnica = FAMILIAS[familia]
    return dict(familia=familia, hipotesis=hipotesis, tecnica=tecnica, variable=variable,
                contraste=contraste, n=n, efecto=efecto, unidad=unidad,
                estadistico=estadistico, p=p, **detalle)


def _permutar(valores, grupos, rng):
    salida = valores.copy()
    for grupo in grupos:
        salida[grupo] = rng.permutation(valores[grupo])
    return salida


def _grupos(codigos):
    return [np.flatnonzero(codigos == i) for i in np.unique(codigos)]


def _uniformidad(codigos, config, rng):
    filas = []
    for variable, k in CODIFICACIONES.items():
        valores = codigos[variable]
        n = len(valores)
        conteos = np.bincount(valores, minlength=k)
        h = entropia(conteos)
        h_max = np.log2(k)
        nulos = rng.multinomial(n, np.full(k, 1 / k), size=config.permutaciones)
        deficits = h_max - entropia(nulos)
        deficit = h_max - h
        chi2 = np.sum((conteos - n / k) ** 2) / (n / k)
        filas.append(_fila(
            "entropia", variable, "Distribución equiprobable", n, np.sqrt(chi2 / n), "w de Cohen",
            deficit, float(p_permutacion(deficit, deficits)), entropia_bits=h,
            entropia_miller_madow_bits=entropia(conteos, miller_madow=True),
            entropia_maxima_bits=h_max, entropia_normalizada=h / h_max,
            referencia_inf=np.quantile(deficits, config.alpha / 2),
            referencia_sup=np.quantile(deficits, 1 - config.alpha / 2),
        ))
    return filas


def _acf_y_rachas(codigos, tramos, config):
    numeros = codigos["numero"]
    indicadores = np.column_stack([
        numeros % 2 == 0, numeros < 50,
        codigos["decena"][:, None] == np.arange(10),
        codigos["terminacion"][:, None] == np.arange(10),
    ])
    nombres = ["Par", "Bajo (00–49)", *(f"Decena {i}" for i in range(10)),
               *(f"Terminación {i}" for i in range(10))]
    series = np.column_stack([*codigos.values(), indicadores])
    n = len(series)
    acf, pares = acf_segmentada(series, tramos, config.max_retardo)
    # Para indicadores raros, la aproximación normal necesita suficientes coincidencias.
    proporciones = indicadores.mean(axis=0)
    minimo = np.r_[np.full(3, 1.), np.minimum(proporciones, 1 - proporciones) ** 2]
    soporte = (pares[:, None] >= 30) & (pares[:, None] * minimo >= 5)
    error = np.sqrt(pares) / n
    centro = -pares / (n * (n - 1)) if n > 1 else np.full(len(pares), np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = (acf - centro[:, None]) / error[:, None]
    p = np.where(soporte, 2 * stats.norm.sf(abs(z)), np.nan)
    margen = stats.norm.isf(config.alpha / 2) * error
    filas = []
    for i, nombre in enumerate([*codigos, *nombres]):
        for j in range(config.max_retardo):
            filas.append(_fila(
                "acf", nombre, str(j + 1), int(pares[j]), acf[j, i], "r", z[j, i], p[j, i],
                retardo=j + 1, referencia_inf=centro[j] - margen[j] if soporte[j, i] else np.nan,
                referencia_sup=centro[j] + margen[j] if soporte[j, i] else np.nan,
            ))
        for h in RETARDOS_LJUNG_BOX:
            if h > config.max_retardo:
                continue
            disponible = soporte[:h, i].all() and np.isfinite(acf[:h, i]).all()
            q = n * (n + 2) * np.sum(acf[:h, i] ** 2 / pares[:h]) if disponible else np.nan
            efecto = np.sqrt(np.mean(acf[:h, i] ** 2)) if disponible else np.nan
            filas.append(_fila("ljung_box", nombre, f"1–{h}", n, efecto, "r RMS", q, stats.chi2.sf(q, h),
                               retardo=h, pares_minimos=int(pares[h - 1])))
    observadas, esperadas, z, p = rachas_binarias(indicadores, tramos)
    for i, nombre in enumerate(nombres):
        filas.append(_fila(
            "rachas", nombre, "Categoría frente al resto", n, (observadas[i] - esperadas[i]) / n,
            "Exceso de rachas por sorteo", z[i], p[i], rachas_observadas=observadas[i],
            rachas_esperadas=esperadas[i],
        ))
    return filas


def _dependencia_agrupada(muestra, codigos, config, rng, detalles):
    lags = {k: np.concatenate([
        np.arange(s.start + k, s.stop) for s in muestra.tramos
    ]) for k in RETARDOS_IM if k <= config.max_retardo}
    consultas_im = [(var, k, destinos, size) for var, size in CODIFICACIONES.items()
                    for k, destinos in lags.items() if len(destinos)]
    destinos_1 = lags[1]

    def medir(valores):
        medidas = _codificar(valores)
        im = [tabla(medidas[v][indices - k], medidas[v][indices], size, size)
              for v, k, indices, size in consultas_im]
        trans = [tabla(medidas[a][destinos_1 - 1], medidas[b][destinos_1], 10, 10) for a, b in TRANSICIONES]
        return im, trans

    observadas_im, observadas_trans = medir(muestra.numeros)
    nulas_im = np.empty((config.permutaciones, len(consultas_im)))
    nulas_trans = np.empty((config.permutaciones, len(TRANSICIONES)))
    tramos = muestra.tramos
    for i in range(config.permutaciones if len(destinos_1) else 0):
        im, trans = medir(_permutar(muestra.numeros, tramos, rng))
        nulas_im[i] = [informacion_mutua(t)[0] for t in im]
        nulas_trans[i] = [asociacion(t)[0] for t in trans]

    filas, matrices = [], []
    for i, (variable, k, indices, _) in enumerate(consultas_im):
        conteos = observadas_im[i]
        im, h_cond = informacion_mutua(conteos)
        h_destino = entropia(conteos.sum(axis=0), miller_madow=True)
        nulo = nulas_im[:, i]
        exceso = im - nulo.mean()
        filas.append(_fila(
            "informacion_mutua", variable, str(k), len(indices), exceso, "bits sobre el nulo",
            im, float(p_permutacion(im, nulo)), retardo=k, im_nula_media_bits=nulo.mean(),
            entropia_condicional_bits=h_cond, entropia_condicional_corregida_bits=h_destino - exceso,
            referencia_inf=np.quantile(nulo, config.alpha / 2),
            referencia_sup=np.quantile(nulo, 1 - config.alpha / 2),
        ))
    for i, (origen, destino) in enumerate(TRANSICIONES):
        conteos = observadas_trans[i]
        chi2, v, _ = asociacion(conteos)
        n = int(conteos.sum())
        p = float(p_permutacion(chi2, nulas_trans[:, i])) if n else np.nan
        nombre = f"{origen} → {destino}"
        filas.append(_fila("transiciones", nombre, "Sorteo consecutivo", n, v, "V de Cramér", chi2, p))
        if detalles:
            totales = conteos.sum(axis=1)
            margenes = conteos.sum(axis=0)
            for a, b in np.ndindex(conteos.shape):
                matrices.append(dict(
                    transicion=nombre, origen=a, destino=b, conteo=conteos[a, b],
                    esperado=totales[a] * margenes[b] / n if n else np.nan,
                    probabilidad=conteos[a, b] / totales[a] if totales[a] else np.nan,
                    probabilidad_independencia=margenes[b] / n if n else np.nan,
                ))
    return filas, matrices


def _calendario(muestra, codigos, config, rng, detalles):
    x = muestra.instantes.dt
    anio, niveles_anio = pd.factorize(x.year, sort=True)
    hora = x.hour.to_numpy() * 60 + x.minute.to_numpy()
    horario = np.digitize(hora, (15 * 60, 18 * 60 + 30))
    dia = x.day_of_week.to_numpy()
    disenos = (
        ("cambio_anual", "Año", anio, niveles_anio, horario),
        ("calendario", "Horario", horario, HORARIOS, anio),
        ("calendario", "Día de semana", dia, DIAS, anio * len(HORARIOS) + horario),
    )
    filas, distribuciones = [], []
    for familia, contraste, grupos, etiquetas, estratos in disenos:
        estratos = _grupos(estratos)
        n_grupos = len(etiquetas)

        def medir(numeros):
            medidas = _codificar(numeros)
            return [tabla(grupos, medidas[v], n_grupos, k) for v, k in CODIFICACIONES.items()]

        observadas = medir(codigos["numero"])
        nulas = np.full((config.permutaciones, len(observadas)), np.nan)
        if np.unique(grupos).size > 1:
            for i in range(config.permutaciones):
                conteos = medir(_permutar(muestra.numeros, estratos, rng))
                nulas[i] = [asociacion(t)[0] for t in conteos]
        for i, (variable, conteos) in enumerate(zip(CODIFICACIONES, observadas)):
            chi2, v, _ = asociacion(conteos)
            p = float(p_permutacion(chi2, nulas[:, i]))
            filas.append(_fila(familia, variable, contraste, len(grupos), v, "V de Cramér", chi2, p))
            if detalles:
                marginal = conteos.sum(axis=0)
                for etiqueta, fila in zip(etiquetas, conteos):
                    n = int(fila.sum())
                    if not n:
                        continue
                    distancia = distancia_js(fila, marginal - fila) if n < len(grupos) else np.nan
                    distribuciones.extend(dict(
                        agrupacion=contraste, grupo=str(etiqueta), variable=variable, categoria=j,
                        n=n, conteo=c, probabilidad=c / n, distancia_vs_resto=distancia,
                    ) for j, c in enumerate(fila))
    return filas, distribuciones


def _preparar_ventana(muestra, ancho):
    paso = ancho // 10
    posiciones = np.arange(len(muestra.numeros))
    bloques = np.zeros(len(posiciones), dtype=int)
    centro = []
    finales = []
    acumulados = []
    inicio_bloque = 0
    for tramo in muestra.tramos:
        n = tramo.stop - tramo.start
        if n < 2 * ancho:
            continue
        n_bloques = n // paso
        indices = np.arange(10, n_bloques - 9)
        centro.extend(tramo.start + indices * paso)
        acumulados.extend(inicio_bloque + indices)
        fin = tramo.start + n_bloques * paso
        bloques[tramo.start:fin] = 1 + inicio_bloque + (posiciones[tramo.start:fin] - tramo.start) // paso
        finales.extend([tramo.start] * len(indices))
        inicio_bloque += n_bloques
    return bloques * 100, np.asarray(acumulados, dtype=int), np.asarray(centro, dtype=int), finales, inicio_bloque


def _medir_ventana(valores, bloques, centros, n_bloques):
    conteos = np.bincount(bloques + valores, minlength=(n_bloques + 1) * 100).reshape(-1, 100)[1:]
    prefix = np.vstack([np.zeros((1, 100), dtype=int), conteos.cumsum(axis=0)])
    izquierda = prefix[centros] - prefix[centros - 10]
    derecha = prefix[centros + 10] - prefix[centros]
    grupos_i = izquierda.reshape(-1, 10, 10)
    grupos_d = derecha.reshape(-1, 10, 10)
    return np.array([
        distancia_js(izquierda, derecha),
        distancia_js(grupos_i.sum(axis=2), grupos_d.sum(axis=2)),
        distancia_js(grupos_i.sum(axis=1), grupos_d.sum(axis=1)),
    ])


def _cambios(muestra, config, rng, detalles):
    filas, curvas = [], []
    disenos = {ancho: _preparar_ventana(muestra, ancho) for ancho in VENTANAS}
    disenos = {ancho: d for ancho, d in disenos.items() if len(d[1])}
    if not disenos:
        return filas, curvas
    tramos = muestra.tramos
    nulos = np.empty((config.permutaciones, len(disenos), len(CODIFICACIONES)))
    for i in range(config.permutaciones):
        permutada = _permutar(muestra.numeros, tramos, rng)
        for j, (bloques, centros, _, _, n_bloques) in enumerate(disenos.values()):
            nulos[i, j] = _medir_ventana(permutada, bloques, centros, n_bloques).max(axis=1)
    for j, (ancho, (bloques, centros, posiciones, tramos_inicio, n_bloques)) in enumerate(disenos.items()):
        valores = _medir_ventana(muestra.numeros, bloques, centros, n_bloques)
        for k, (variable, distancias) in enumerate(zip(CODIFICACIONES, valores)):
            maximo = int(distancias.argmax())
            nulo = nulos[:, j, k]
            referencia = float(np.quantile(nulo, 1 - config.alpha))
            filas.append(_fila(
                "ventanas", variable, str(ancho), 2 * ancho, distancias[maximo], "Distancia Jensen–Shannon",
                distancias[maximo], float(p_permutacion(distancias[maximo], nulo)),
                ventana=ancho, cortes_evaluados=len(centros),
                sorteo_cambio=muestra.sorteos[posiciones[maximo]],
                fecha_cambio=muestra.instantes.iat[posiciones[maximo]], referencia_sup=referencia,
            ))
            if detalles:
                curvas.extend(dict(
                    variable=variable, ventana=ancho, sorteo=muestra.sorteos[pos],
                    instante=muestra.instantes.iat[pos], tramo=inicio, distancia=distancia,
                    referencia_sup=referencia,
                ) for pos, inicio, distancia in zip(posiciones, tramos_inicio, distancias))
    return filas, curvas


def _espectros(muestra, codigos):
    filas, espectros = [], []
    tramo = max(muestra.tramos, key=lambda s: s.stop - s.start)
    tiempo = (muestra.instantes - muestra.instantes.iat[0]).dt.total_seconds().to_numpy() / 86_400
    for variable, valores in codigos.items():
        if np.ptp(valores) == 0:
            continue
        # Usa el tramo continuo más largo para las frecuencias en índice de sorteo.
        n_tramo = tramo.stop - tramo.start
        if n_tramo >= 8 and np.ptp(valores[tramo]) > 0:
            frecuencia, potencia = signal.periodogram(valores[tramo], scaling="spectrum")
            # Omite la frecuencia cero. Reduce la resolución exportada manteniendo el pico de cada bloque.
            grupos = np.array_split(np.arange(1, len(frecuencia)), min(750, len(frecuencia) - 1))
            picos = [g[potencia[g].argmax()] for g in grupos]
            espectros.append((variable, "Sorteos", n_tramo, frecuencia[picos],
                              potencia[picos] / np.var(valores[tramo])))
        # Lomb–Scargle usa las marcas reales, con muestreo irregular y sin rellenar huecos.
        if len(tiempo) >= 8 and tiempo[-1] >= 4:
            frecuencia = np.geomspace(1 / min(365., tiempo[-1] / 2), 2., 420)
            # Conserva también las frecuencias de semana y día en la rejilla.
            frecuencia = np.unique(np.r_[frecuencia, 1 / 7, 1.])
            with np.errstate(invalid="ignore", divide="ignore"):
                potencia = signal.lombscargle(tiempo, valores, 2 * np.pi * frecuencia,
                                              normalize=True, floating_mean=True)
            validas = np.isfinite(potencia) & (potencia >= 0) & (potencia <= 1)
            if validas.any():
                espectros.append((variable, "Días", len(tiempo), frecuencia[validas], potencia[validas]))
    datos = []
    for variable, unidad, n, frecuencia, potencia in espectros:
        pico = potencia.argmax()
        filas.append(_fila(
            "espectro", variable, unidad, n, potencia[pico], "Potencia normalizada", potencia[pico],
            np.nan, periodo_pico=1 / frecuencia[pico],
        ))
        datos.extend(dict(variable=variable, eje=unidad, periodo=1 / f, potencia=p)
                     for f, p in zip(frecuencia[::-1], potencia[::-1]))
    return filas, datos


def _evaluar(muestra, config, semilla, *, detalles):
    rng = [np.random.default_rng(s) for s in semilla.spawn(4)]
    codigos = _codificar(muestra.numeros)
    filas = _uniformidad(codigos, config, rng[0])
    filas.extend(_acf_y_rachas(codigos, muestra.tramos, config))
    dependencia, matrices = _dependencia_agrupada(muestra, codigos, config, rng[1], detalles)
    calendario, distribuciones = _calendario(muestra, codigos, config, rng[2], detalles)
    cambios, ventanas = _cambios(muestra, config, rng[3], detalles)
    filas.extend(dependencia + calendario + cambios)
    espectro = []
    if detalles:
        picos, espectro = _espectros(muestra, codigos)
        filas.extend(picos)
    return pd.DataFrame(filas), ventanas, matrices, distribuciones, espectro


def _clasificar(pruebas, bloques, alpha):
    llaves = ["familia", "variable", "contraste"]
    pruebas["p_ajustado"] = pruebas.groupby("familia", sort=False)["p"].transform(ajustar_holm)
    for i, bloque in enumerate(bloques, start=1):
        reducido = bloque[llaves + ["n", "efecto", "p"]].rename(
            columns={columna: f"{columna}_mitad_{i}" for columna in ("n", "efecto", "p")}
        )
        pruebas = pruebas.merge(reducido, on=llaves, how="left", validate="one_to_one")
    columnas_de_mitades = ["p_mitad_1", "p_mitad_2"]
    comparable = pruebas[columnas_de_mitades].notna().all(axis=1)
    repetido = pruebas[columnas_de_mitades].le(alpha).all(axis=1)
    con_signo = pruebas["familia"].isin(("acf", "rachas", "informacion_mutua"))
    misma_direccion = (
        np.sign(pruebas["efecto"]).eq(np.sign(pruebas["efecto_mitad_1"]))
        & np.sign(pruebas["efecto"]).eq(np.sign(pruebas["efecto_mitad_2"]))
    )
    estable = repetido & (~con_signo | misma_direccion)
    pruebas["estabilidad"] = np.select(
        [estable, comparable], ["Evidencia nominal en ambas mitades", "Sin respaldo en ambas mitades"],
        default="Dos mitades evaluables no disponibles",
    )
    candidato = pruebas["p_ajustado"].le(alpha) & estable & pruebas["familia"].isin(("acf", "informacion_mutua"))
    exploratorio = pruebas["p"].le(alpha) | pruebas["familia"].eq("espectro")
    pruebas["clasificacion"] = np.select(
        [candidato, exploratorio], ["Candidato para validación predictiva", "Exploratorio"],
        default="Sin evidencia suficiente",
    )
    return pruebas


def analizar_azar(historial, config=ConfiguracionAzar()):
    """Ejecuta las familias predefinidas y repite contrastes en dos mitades temporales."""
    exigir_local()
    reloj = perf_counter()
    secuencia = preparar_secuencia(historial)
    observables = secuencia.filas_validas & ~secuencia.ambiguas & ~secuencia.inversiones
    indices = np.flatnonzero(observables)
    if len(indices) < 2:
        raise ValueError("Se necesitan al menos dos registros válidos e inequívocos.")
    anterior_valido = np.r_[False, observables[:-1]]
    continuos = secuencia.transiciones_validas & observables & anterior_valido
    pares_excluidos = secuencia.exclusiones.copy()
    pares_excluidos["cronologia_ambigua"] += int((secuencia.transiciones_validas & ~continuos).sum())
    muestra = _Muestra(
        secuencia.numeros[indices], secuencia.instantes.iloc[indices].reset_index(drop=True),
        secuencia.datos["sorteo"].iloc[indices].to_numpy(dtype=int),
        np.r_[np.flatnonzero(~continuos[indices]), len(indices)],
    )
    semillas = np.random.SeedSequence(config.semilla).spawn(3)
    globales, ventanas, transiciones, calendario, espectro = _evaluar(muestra, config, semillas[0], detalles=True)
    corte = len(indices) // 2
    mitades = (muestra.recortar(0, corte), muestra.recortar(corte, len(indices)))
    pruebas = _clasificar(globales, [
        _evaluar(parte, config, semilla, detalles=False)[0] for parte, semilla in zip(mitades, semillas[1:])
    ], config.alpha)
    metadatos = {
        "version": 1, "configuracion": asdict(config), "filas": len(historial), "validos": len(indices),
        "dependencias": {nombre: version(nombre) for nombre in ("numpy", "pandas", "scipy")},
        "filas_invalidas": int((~secuencia.filas_validas).sum()),
        "filas_ambiguas": int((secuencia.filas_validas & (secuencia.ambiguas | secuencia.inversiones)).sum()),
        "pares_excluidos": pares_excluidos, "longitudes_tramos": np.diff(muestra.cortes).tolist(),
        "primer_sorteo": int(muestra.sorteos[0]), "ultimo_sorteo": int(muestra.sorteos[-1]),
        "primer_instante": str(muestra.instantes.iat[0]), "ultimo_instante": str(muestra.instantes.iat[-1]),
        "mitades": [{"n": len(parte.numeros), "desde": str(parte.instantes.iat[0]),
                     "hasta": str(parte.instantes.iat[-1])} for parte in mitades],
        "sha256_historial_normalizado": sha256(secuencia.datos.to_csv(index=False).encode()).hexdigest(),
        "segundos_analisis": perf_counter() - reloj,
    }
    return ResultadoAzar(
        metadatos, pruebas,
        pd.DataFrame(ventanas, columns=["variable", "ventana", "sorteo", "instante", "tramo",
                                        "distancia", "referencia_sup"]),
        pd.DataFrame(transiciones), pd.DataFrame(calendario),
        pd.DataFrame(espectro, columns=["variable", "eje", "periodo", "potencia"]),
    )
