import json
from collections import deque
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from importlib.metadata import version
from time import perf_counter
from uuid import uuid4

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from src.prediction.backtest_metrics import detallar_predicciones
from src.prediction.configuration import PERFILES_BACKTESTING
from src.prediction.features import crear_caracteristicas
from src.prediction.markov import objetivos_con_predecesores, preparar_secuencia, suavizar_transiciones
from src.prediction.ml_model import CARACTERISTICAS, entrenar_modelo_ml, obtener_probabilidades
from src.prediction.rolling import modelo_ventana_movil
from src.prediction.tree_model import crear_modelo_arboles, entrenar_modelo_arboles, obtener_probabilidades_arboles


VENTANAS = {"movil-100": 100, "movil-250": 250, "movil-500": 500, "movil-1000": 1000}
ESTRATEGIAS = {
    "uniforme": "Uniforme",
    "bayesiano": "Bayesiano acumulativo",
    **{clave: f"Frecuencia móvil · {n}" for clave, n in VENTANAS.items()},
    "exponencial": "Frecuencia exponencial",
    "markov": "Markov adaptativo",
    "logistica": "Regresión logística",
    "arboles": "Árboles potenciados",
}
COSTOSAS = ("logistica", "arboles")
RAPIDAS = tuple(clave for clave in ESTRATEGIAS if clave not in COSTOSAS)
TIPO_SIMULACION = "simulacion_retrospectiva"
SEMIVIDA = 250
MEZCLA_UNIFORME_ML = 0.001
UNIFORME = np.full(100, 0.01)


@dataclass(frozen=True)
class ConfiguracionBacktest:
    estrategias: tuple[str, ...] = RAPIDAS
    inicio: int = 500
    reentrenar_cada: int = 100
    desde: date | None = None
    hasta: date | None = None
    perfil: str = "predictor"


@dataclass
class ResultadoBacktest:
    historial: pd.DataFrame
    probabilidades: np.ndarray
    exclusiones: pd.DataFrame
    metadatos: dict


def parametros_estrategias(config):
    perfil = PERFILES_BACKTESTING[config.perfil]
    opciones = {
        "uniforme": {},
        "bayesiano": {"alpha": 1},
        **{clave: {"ventana": n, "alpha": 1} for clave, n in VENTANAS.items()},
        "exponencial": {"semivida": SEMIVIDA, "alpha": 1},
        "markov": {"intensidad": perfil.intensidad_markov, "previa": "uniforme"},
    }
    periodicidad = {"cada": config.reentrenar_cada, "mezcla_uniforme": MEZCLA_UNIFORME_ML}
    opciones["logistica"] = {**periodicidad, "C": perfil.c_logistica}
    if "arboles" in config.estrategias:
        arboles = crear_modelo_arboles(early_stopping=False).named_steps["clasificador"]
        opciones["arboles"] = {**periodicidad, **arboles.get_params(deep=False)}
    return opciones


class _Frecuencias:
    def __init__(self, estrategias, intensidad_markov):
        self.intensidad_markov = intensidad_markov
        self.n = 0
        self.conteos = np.zeros(100)
        self.ventanas = {
            VENTANAS[clave]: np.zeros(100) for clave in estrategias if clave in VENTANAS
        }
        self.recientes = deque(maxlen=max(self.ventanas, default=0))
        self.ponderados = np.zeros(100)
        self.quiere_exponencial = "exponencial" in estrategias
        self.transiciones = np.zeros((100, 100)) if "markov" in estrategias else None
        self.n_transiciones = 0

    def incorporar(self, numero, anterior):
        self.n += 1
        self.conteos[numero] += 1
        for ventana, conteos in self.ventanas.items():
            if len(self.recientes) >= ventana:
                conteos[self.recientes[-ventana]] -= 1
            conteos[numero] += 1
        self.recientes.append(numero)
        if self.quiere_exponencial:
            self.ponderados *= 2 ** (-1 / SEMIVIDA)
            self.ponderados[numero] += 1
        if self.transiciones is not None and anterior is not None:
            self.transiciones[anterior, numero] += 1
            self.n_transiciones += 1

    def predecir(self, estrategia, anterior):
        if estrategia == "uniforme":
            return UNIFORME, 0
        if estrategia == "markov":
            fila = self.transiciones[anterior]
            return suavizar_transiciones(fila, self.intensidad_markov, UNIFORME), self.n_transiciones
        if estrategia in VENTANAS:
            ventana = VENTANAS[estrategia]
            conteos, n = self.ventanas[ventana], min(self.n, ventana)
        elif estrategia == "exponencial":
            conteos, n = self.ponderados, self.n
        else:
            conteos, n = self.conteos, self.n
        return (conteos + 1) / (conteos.sum() + 100), n


class _ModelosCostosos:
    def __init__(self, estrategias, secuencia, periodicidad, c_logistica):
        self.c_logistica = c_logistica
        self.estrategias = estrategias
        self.periodicidad = periodicidad
        self.modelos = {}
        self.ultimo_ajuste = 0
        self.n = 0
        self.ajustes = 0
        self.datos = crear_caracteristicas(secuencia, secuencia_ordenada=True)
        self.entradas = self.datos[CARACTERISTICAS]
        self.elegibles = objetivos_con_predecesores(secuencia, 3)
        self.indices = []
        self.clases = set()

    def incorporar(self, indice, ganador):
        if self.elegibles[indice]:
            self.indices.append(indice)
            self.clases.add(ganador)

    def predecir(self, indice, n_observados):
        if not self.modelos or n_observados - self.ultimo_ajuste >= self.periodicidad:
            self.n = len(self.indices)
            train = self.datos.iloc[self.indices]
            for clave in self.estrategias:
                self.modelos[clave] = (
                    entrenar_modelo_ml(train, c=self.c_logistica) if clave == "logistica"
                    else entrenar_modelo_arboles(train, early_stopping=False)
                )
            self.ultimo_ajuste = n_observados
            self.ajustes += 1
        # La fila entregada a los estimadores contiene solo sus características.
        entrada = self.entradas.iloc[indice:indice + 1]
        for clave, modelo in self.modelos.items():
            predecir = obtener_probabilidades if clave == "logistica" else obtener_probabilidades_arboles
            probabilidades = predecir(modelo, entrada)[0]
            yield clave, (1 - MEZCLA_UNIFORME_ML) * probabilidades + MEZCLA_UNIFORME_ML / 100, self.n


def simular_backtesting(historial, config=ConfiguracionBacktest(), *, progreso=None):
    """Evalúa un prefijo creciente. El ganador de cada objetivo se incorpora al final del paso."""
    inicio_reloj = perf_counter()
    inicio_utc = datetime.now(timezone.utc).isoformat()
    if config.inicio < 0 or config.reentrenar_cada < 1:
        raise ValueError("El período inicial debe ser no negativo y la frecuencia debe ser positiva.")
    if config.desde and config.hasta and config.desde > config.hasta:
        raise ValueError("El inicio del período debe preceder a su fin.")
    estrategias = tuple(dict.fromkeys(("uniforme", *config.estrategias)))
    if set(estrategias) - ESTRATEGIAS.keys():
        raise ValueError("Hay estrategias desconocidas.")
    if config.perfil not in PERFILES_BACKTESTING:
        raise ValueError("El perfil de backtesting no se reconoce.")

    secuencia = preparar_secuencia(historial, causal=True)
    datos = secuencia.datos
    validos = secuencia.filas_validas & ~secuencia.ambiguas
    ids = datos["sorteo"].to_numpy(dtype=np.int64, na_value=0)
    fechas = datos["fecha"]
    dentro = pd.Series(True, index=datos.index)
    if config.desde:
        dentro &= fechas >= pd.Timestamp(config.desde)
    if config.hasta:
        dentro &= fechas <= pd.Timestamp(config.hasta)
    dentro = (dentro | fechas.isna()).to_numpy()
    costosas = tuple(clave for clave in COSTOSAS if clave in estrategias)
    lag = 3 if costosas else int("markov" in estrategias)
    continuos = objetivos_con_predecesores(secuencia, lag)
    opciones = parametros_estrategias(config)
    simples = _Frecuencias(estrategias, opciones["markov"]["intensidad"])
    ml = (
        _ModelosCostosos(costosas, secuencia, config.reentrenar_cada, opciones["logistica"]["C"])
        if costosas else None
    )
    ejecucion = uuid4().hex
    parametros_json = {clave: json.dumps(opciones[clave], sort_keys=True) for clave in estrategias}
    columnas = [
        "ejecucion", "tipo", "sorteo", "fecha", "hora", "estrategia", "configuracion",
        "ultimo_sorteo_conocido", "datos_entrenamiento", "ganador",
    ]
    filas = []
    exclusiones = []
    probabilidades = np.empty((int(dentro.sum()) * len(estrategias), 100))
    ultimo = None
    hoy = fechas.to_numpy()
    horas = datos["hora"].to_numpy()

    with threadpool_limits(limits=2) if ml else nullcontext():
        for i, numero in enumerate(secuencia.numeros):
            anterior = secuencia.numeros[i - 1] if secuencia.transiciones_validas[i] else None
            if dentro[i]:
                motivo = None
                if not validos[i]:
                    motivo = "dato inválido" if not secuencia.filas_validas[i] else "cronología ambigua"
                elif simples.n < config.inicio:
                    motivo = "entrenamiento inicial"
                elif not continuos[i]:
                    motivo = "predecesores consecutivos insuficientes"
                elif ml and len(ml.clases) < 2:
                    motivo = "entrenamiento ML sin dos clases"
                if motivo:
                    exclusiones.append((ids[i] or None, hoy[i], horas[i], motivo))
                else:
                    estimaciones = {
                        clave: simples.predecir(clave, anterior)
                        for clave in estrategias if clave not in costosas
                    }
                    if ml:
                        estimaciones.update({clave: (p, n) for clave, p, n in ml.predecir(i, simples.n)})
                    for clave in estrategias:
                        distribucion, muestra = estimaciones[clave]
                        probabilidades[len(filas)] = distribucion
                        filas.append((
                            ejecucion, TIPO_SIMULACION, ids[i], hoy[i], horas[i], clave,
                            parametros_json[clave], ultimo, muestra, f"{numero:02d}",
                        ))
            if validos[i]:
                simples.incorporar(numero, anterior)
                ultimo = ids[i]
                if ml:
                    ml.incorporar(i, numero)
            if progreso and ((i + 1) % 100 == 0 or i + 1 == len(datos)):
                progreso((i + 1) / len(datos))

    detalle = pd.DataFrame(filas, columns=columnas)
    detalle["ultimo_sorteo_conocido"] = pd.array([fila[7] for fila in filas], dtype="Int64")
    probabilidades = probabilidades[:len(filas)].copy()
    detalle = pd.concat([detalle, detallar_predicciones(probabilidades, detalle["ganador"])], axis=1)
    return ResultadoBacktest(
        detalle, probabilidades,
        pd.DataFrame(exclusiones, columns=["sorteo", "fecha", "hora", "motivo"]),
        {
            "ejecucion": ejecucion, "tipo": TIPO_SIMULACION, "version": 1,
            "inicio_utc": inicio_utc,
            "dependencias": {nombre: version(nombre) for nombre in ("numpy", "pandas", "scikit-learn")},
            "configuracion": {**asdict(config), "estrategias": estrategias,
                              "desde": config.desde.isoformat() if config.desde else None,
                              "hasta": config.hasta.isoformat() if config.hasta else None},
            "parametros": {clave: opciones[clave] for clave in estrategias},
            "sha256_historial": sha256(datos.to_csv(index=False).encode("utf-8")).hexdigest(),
            "ajustes_por_modelo": ml.ajustes if ml else 0,
            "segundos_simulacion": perf_counter() - inicio_reloj,
        },
    )


def backtesting_ventana_movil(
    numeros,
    ventana=100,
    alpha=1.0,
    inicio=1000,
):
    """
    Simula predicciones cronológicas.

    Cada predicción utiliza solamente los sorteos
    anteriores al resultado que se intenta predecir.
    """

    historial = list(numeros)

    if ventana <= 0:
        raise ValueError("La ventana debe ser positiva.")

    if not 0 < inicio < len(historial):
        raise ValueError("Inicio inválido.")

    if ventana > inicio:
        raise ValueError(
            "La ventana no puede superar el historial inicial."
        )

    numeros_validos = {f"{n:02d}" for n in range(100)}

    if any(numero not in numeros_validos for numero in historial):
        raise ValueError("Hay números inválidos.")

    perdidas = []
    aciertos_top_5 = 0

    for indice in range(inicio, len(historial)):
        anteriores = historial[:indice]

        modelo = modelo_ventana_movil(
            anteriores,
            ventana=ventana,
            alpha=alpha,
        )

        probabilidades = modelo.probabilidades()
        resultado_real = historial[indice]

        probabilidad_real = float(
            probabilidades.loc[resultado_real]
        )

        perdidas.append(-np.log(probabilidad_real))

        top_5 = set(modelo.ranking(5)["Número"])

        if resultado_real in top_5:
            aciertos_top_5 += 1

    total_predicciones = len(perdidas)

    return {
        "ventana": ventana,
        "alpha": alpha,
        "predicciones": total_predicciones,
        "log_loss": float(np.mean(perdidas)),
        "aciertos_top_5": aciertos_top_5,
        "porcentaje_top_5": (
            aciertos_top_5 / total_predicciones * 100
        ),
    }
