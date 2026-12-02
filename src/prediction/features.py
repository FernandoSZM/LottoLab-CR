from datetime import time

import pandas as pd

from src.prediction.markov import SecuenciaSorteos, objetivos_con_predecesores, preparar_secuencia


def _calendario(datos):
    datos["dia_semana"] = datos["fecha"].dt.day_of_week.fillna(-1).astype("int32")
    datos["mes"] = datos["fecha"].dt.month.fillna(-1).astype("int32")
    datos["horario"] = datos["hora"].astype("string").str[:5]
    return datos


def _agregar_rezagos(datos, anteriores):
    for origen, numeros in zip(("anterior", "hace_2", "hace_3"), anteriores):
        datos[f"numero_{origen}"] = numeros
        datos[f"terminacion_{origen}"] = datos[f"numero_{origen}"].str[-1]
    return datos


def _secuencia(historial):
    if isinstance(historial, SecuenciaSorteos):
        return historial
    return preparar_secuencia(historial, causal=True)


def crear_caracteristicas(historial, *, secuencia_ordenada=False):
    """Construye rezagos consecutivos. La opción ordenada conserva las posiciones."""
    secuencia = _secuencia(historial)
    datos = _calendario(secuencia.datos.copy())
    anteriores = [
        datos["numero"].shift(lag).where(objetivos_con_predecesores(secuencia, lag))
        for lag in (1, 2, 3)
    ]
    datos = _agregar_rezagos(datos, anteriores)
    if secuencia_ordenada:
        return datos
    return datos.loc[datos["numero_hace_3"].notna()].reset_index(drop=True)


def validar_objetivo_futuro(secuencia, fecha_objetivo, hora_objetivo):
    if len(secuencia.datos) < 3:
        raise ValueError("Se necesitan al menos tres sorteos anteriores.")
    fecha = pd.Timestamp(fecha_objetivo).normalize()
    hora = str(hora_objetivo)[:5]
    hora_local = time.fromisoformat(hora)
    instante = fecha + pd.Timedelta(hours=hora_local.hour, minutes=hora_local.minute)
    if pd.isna(instante) or not (secuencia.instantes.max() < instante):
        raise ValueError("El sorteo objetivo debe ser posterior al último sorteo del historial.")
    return fecha, hora


def crear_caracteristicas_futuras(historial, fecha_objetivo, hora_objetivo):
    """Usa el calendario del objetivo y los tres últimos resultados consecutivos conocidos."""
    secuencia = _secuencia(historial)
    fecha, hora = validar_objetivo_futuro(secuencia, fecha_objetivo, hora_objetivo)
    if not objetivos_con_predecesores(secuencia, 2)[-1]:
        raise ValueError("Se necesitan tres sorteos anteriores consecutivos e inequívocos.")

    entrada = _calendario(pd.DataFrame({"fecha": [fecha], "hora": [hora]}))
    anteriores = [pd.Series([numero], dtype="string") for numero in secuencia.datos["numero"].iloc[-3:][::-1]]
    return _agregar_rezagos(entrada, anteriores).drop(columns=["fecha", "hora"])
