from collections import deque

import numpy as np

from src.prediction.markov import suavizar_transiciones


VENTANAS = {"movil-100": 100, "movil-250": 250, "movil-500": 500, "movil-1000": 1000}
ESTRATEGIAS_RAPIDAS = {
    "uniforme": "Uniforme",
    "bayesiano": "Bayesiano acumulativo",
    **{clave: f"Frecuencia móvil · {n}" for clave, n in VENTANAS.items()},
    "exponencial": "Frecuencia exponencial",
    "markov": "Markov adaptativo",
}
RAPIDAS = tuple(ESTRATEGIAS_RAPIDAS)
SEMIVIDA = 250
UNIFORME = np.full(100, 0.01)


def parametros_rapidos(intensidad_markov):
    return {
        "uniforme": {},
        "bayesiano": {"alpha": 1},
        **{clave: {"ventana": n, "alpha": 1} for clave, n in VENTANAS.items()},
        "exponencial": {"semivida": SEMIVIDA, "alpha": 1},
        "markov": {"intensidad": intensidad_markov, "previa": "uniforme"},
    }


class Frecuencias:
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
