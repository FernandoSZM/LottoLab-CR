import numpy as np
import plotly.graph_objects as go
import streamlit as st

from dashboard.services import database
from src.prediction.markov import CONFIGURACION_MARKOV, NUMEROS, entrenar_markov, preparar_secuencia


UMBRAL_MUESTRA = 20


@st.cache_data(show_spinner=False, max_entries=2)
def cargar_matriz(historial):
    return entrenar_markov(preparar_secuencia(historial))


def graficar_ranking(conteos, total, color):
    mejores = np.argsort(-conteos, kind="stable")[:10]
    mejores = mejores[conteos[mejores] > 0]
    cantidades = conteos[mejores]
    numeros = [NUMEROS[indice] for indice in mejores]
    frecuencias = cantidades / total
    figura = go.Figure(go.Bar(
        x=cantidades,
        y=numeros,
        orientation="h",
        marker_color=color,
        text=[f"{cantidad} · {frecuencia:.1%}" for cantidad, frecuencia in zip(cantidades, frecuencias)],
        textposition="auto",
        customdata=frecuencias,
        hovertemplate=(
            "%{y} · %{x} de " + str(total)
            + " transiciones<br>Frecuencia observada %{customdata:.2%}<extra></extra>"
        ),
    ))
    figura.update_layout(
        template="plotly_white", height=340, margin=dict(l=10, r=15, t=10, b=15),
        xaxis_title="Conteo", yaxis=dict(type="category", autorange="reversed"),
    )
    return figura


def graficar_matriz(modelo, mostrar_probabilidades):
    denominadores = np.broadcast_to(modelo.conteos.sum(axis=1, keepdims=True), modelo.conteos.shape)
    etiqueta = "Probabilidad (%)" if mostrar_probabilidades else "Conteo"
    valores = modelo.probabilidades * 100 if mostrar_probabilidades else modelo.conteos
    figura = go.Figure(go.Heatmap(
        x=list(NUMEROS),
        y=list(NUMEROS),
        z=valores,
        colorscale=[[0, "#f0fdfa"], [0.55, "#2a9d8f"], [1, "#064e54"]],
        colorbar=dict(title=etiqueta),
        customdata=np.dstack([modelo.conteos, denominadores, modelo.probabilidades]),
        hovertemplate=(
            "Origen %{y} → destino %{x}<br>"
            "Conteo %{customdata[0]:.0f} de %{customdata[1]:.0f} salidas válidas<br>"
            "Probabilidad suavizada %{customdata[2]:.2%}<extra></extra>"
        ),
    ))
    figura.update_layout(template="plotly_white", height=620, margin=dict(l=15, r=15, t=10, b=15))
    figura.update_xaxes(title="Destino", type="category", tickmode="array", tickvals=list(NUMEROS[::10]))
    figura.update_yaxes(
        title="Origen", type="category", autorange="reversed",
        tickmode="array", tickvals=list(NUMEROS[::10]),
    )
    return figura


def mostrar():
    st.title("Transiciones")
    st.caption("Explora qué números salieron antes y después de cada resultado histórico.")

    try:
        historial = database.cargar_sorteos()
    except Exception:
        st.error("No se pudo cargar el historial de sorteos.")
        st.stop()

    if historial.empty:
        st.info("El explorador necesita resultados históricos.")
        st.stop()

    modelo = cargar_matriz(historial)
    numero = st.selectbox("Número", NUMEROS, width=180)
    indice = int(numero)
    salidas = modelo.conteos[indice, :]
    entradas = modelo.conteos[:, indice]
    total_salidas = int(salidas.sum())
    total_entradas = int(entradas.sum())

    apariciones, posteriores, anteriores = st.columns(3)
    apariciones.metric("Apariciones", int(modelo.apariciones[indice]))
    posteriores.metric("Transiciones válidas desde el número", total_salidas)
    anteriores.metric("Transiciones válidas hacia el número", total_entradas)

    despues, antes = st.columns(2)
    for columna, titulo, conteos, total, color in (
        (despues, f"Después de {numero}", salidas, total_salidas, "#0f766e"),
        (antes, f"Antes de {numero}", entradas, total_entradas, "#356783"),
    ):
        with columna:
            st.subheader(titulo)
            if not total:
                st.info("Sin transiciones válidas en esta dirección.")
            else:
                st.caption(f"Frecuencias observadas sobre {total} transiciones válidas.")
                if total < UMBRAL_MUESTRA:
                    st.info(f"Muestra reducida de menos de {UMBRAL_MUESTRA} transiciones.")
                st.plotly_chart(graficar_ranking(conteos, total, color), width="stretch")

    st.subheader("Matriz de transiciones")
    st.caption(f"{modelo.muestra:,} transiciones válidas en el historial. Cada fila parte de un número de origen.")
    vista = st.radio("Vista de la matriz", ("Conteos", "Probabilidades suavizadas"), horizontal=True)
    mostrar_probabilidades = vista == "Probabilidades suavizadas"
    if mostrar_probabilidades:
        intensidad, previa = CONFIGURACION_MARKOV
        st.caption(f"Cada fila suma 100 %. Previa {previa} con intensidad {intensidad}.")
    st.plotly_chart(graficar_matriz(modelo, mostrar_probabilidades), width="stretch")

    with st.expander("Transiciones excluidas"):
        st.write(
            f"Huecos de identificadores · {modelo.exclusiones['huecos']}  \n"
            f"Cronología ambigua · {modelo.exclusiones['cronologia_ambigua']}  \n"
            f"Datos inválidos · {modelo.exclusiones['datos_invalidos']}"
        )


if __name__ == "__main__":
    mostrar()
