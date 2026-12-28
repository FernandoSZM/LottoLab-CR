from datetime import timedelta
from hashlib import sha256

import pandas as pd
from src.public_results import MINIMO

import streamlit as st

from dashboard.components.ui import ranking
from dashboard.services import database
from src.prediction.predictor import MODELOS_DISPONIBLES, generar_prediccion
from src.runtime import exigir_local, fuente_publica, modo

LIGEROS = ("Markov", "Bayesiano", "Uniforme")


def revision(datos):
    return (modo(), fuente_publica(), sha256(pd.util.hash_pandas_object(datos).values.tobytes()).hexdigest())


@st.cache_data(show_spinner=False, max_entries=6)
def _estimar(clave, _historial, fecha, hora, modelo):
    return generar_prediccion(_historial, fecha, hora, modelo, cantidad=10)


def estimar(historial, fecha, hora, modelo, *, historico=False):
    if fuente_publica() == "jps":
        estado = database.estado_jps()
        if len(historial) < MINIMO or (not historico and not estado.estimable) or not historial.equals(database.tabla_jps(estado)):
            raise ValueError("Se requiere un historial oficial continuo y vigente.")
    if modelo not in LIGEROS:
        exigir_local()
    if fuente_publica() == "manual" and len(historial) < MINIMO:
        raise ValueError("Historial manual insuficiente.")
    return _estimar(revision(historial), historial, fecha, hora, modelo)


def mostrar_predictor():
    st.subheader("Predictor experimental")
    st.caption("Ejercicio histórico con un escenario hipotético. No registra predicciones prospectivas.")
    if fuente_publica() == "jps" and len(database.estado_jps().sorteos) < MINIMO:
        st.info("Las estimaciones requieren suficientes resultados oficiales continuos.")
        return
    datos = database.cargar_sorteos()
    if datos.empty:
        st.info("Hace falta un historial para estimar.")
        return
    ultimo = datos.iloc[-1]
    st.caption(f"Corte histórico · Sorteo #{int(ultimo.sorteo)} · {ultimo.fecha:%d/%m/%Y} "
               f"{ultimo.hora} (Costa Rica). No corresponde al próximo sorteo real.")
    local = modo() == "local"
    modelo = st.selectbox("Modelo experimental", MODELOS_DISPONIBLES if local else LIGEROS,
                          index=1 if local else 0)
    ultima = datos.fecha.max()
    fecha = hora = None
    with st.form("predictor"):
        if modelo != "Markov":
            minimo = ultima.date() + timedelta(days=1)
            fecha = st.date_input("Fecha hipotética", value=minimo, min_value=minimo)
            horas = sorted({str(h)[:5] for h in datos.loc[datos.fecha == ultima, "hora"]})
            hora = st.selectbox("Horario observado", horas)
        cantidad = st.selectbox("Mostrar números", [3, 5, 10], index=1, format_func=lambda n: f"Top {n}")
        enviar = st.form_submit_button("Generar estimación", type="primary")
    clave = (revision(datos), modelo)
    if enviar:
        st.session_state.pop("estimacion", None)
        try:
            with st.spinner("Calculando la estimación…"):
                resultado = estimar(datos, fecha, hora, modelo, historico=True)
        except ValueError:
            st.warning("No hay suficientes datos válidos para este modelo o escenario.")
            return
        st.session_state.estimacion = clave, resultado, cantidad
    anterior = st.session_state.get("estimacion")
    if anterior and anterior[0] != clave:
        st.session_state.pop("estimacion", None)
    if anterior and anterior[0] == clave:
        _, resultado, cantidad = anterior
        if modelo == "Uniforme":
            st.info("Todos los números tienen un 1 % de probabilidad. No hay favoritos.")
            return
        if modelo == "Markov":
            st.subheader("Estimación histórica para el siguiente sorteo del escenario")
            st.caption(f"Origen {resultado['numero_origen']} · {resultado['transiciones_origen']} transiciones")
            if not resultado["transiciones_origen"]:
                st.info("Sin transiciones, todos los números tienen el mismo peso.")
                return
        else:
            st.caption(f"{resultado['fecha_objetivo']} · {resultado['hora_objetivo']} · "
                       f"{resultado['sorteos_entrenamiento']} sorteos de entrenamiento")
        ranking(resultado["ranking"].head(cantidad))
        if modelo == "Markov":
            st.dataframe(resultado["ranking"].head(cantidad), hide_index=True)
