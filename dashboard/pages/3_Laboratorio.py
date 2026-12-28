from importlib import import_module
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.components.randomness import mostrar_azar
from dashboard.components.predictor import mostrar_predictor
from src.runtime import modo, fuente_publica


RESULTADOS = Path(__file__).resolve().parents[2] / "results"
INFORMES = {
    "Comparación con Markov": RESULTADOS / "comparacion_markov.csv",
    "Comparación histórica": RESULTADOS / "comparacion_modelos.csv",
}


@st.cache_data(show_spinner=False)
def cargar_comparacion(ruta, fecha_modificacion):
    if Path(ruta).stat().st_mtime_ns != fecha_modificacion:
        raise RuntimeError("El archivo de comparación cambió durante la lectura.")
    return pd.read_csv(ruta)


def mostrar_comparacion():
    st.caption("Compara el desempeño histórico de cada modelo frente a la referencia uniforme.")

    if modo() == "demo":
        st.info("Informe histórico archivado e independiente de la muestra de Inicio. No mide resultados prospectivos.")
    disponibles = {nombre: ruta for nombre, ruta in INFORMES.items() if ruta.is_file()}
    if modo() == "local" and "Comparación con Markov" not in disponibles:
        st.info("Para ver el informe con Markov, genera la comparación con un historial local.")
        st.code(
            "python -m scripts.generar_comparacion --csv data/processed/nuevos_tiempos.csv "
            "--auditoria-jps data/audit/jps",
            language="bash",
        )
    if not disponibles:
        st.info("No hay informes de comparación disponibles.")
        st.stop()

    controles = st.columns(2)
    nombre = controles[0].selectbox("Informe", list(disponibles))
    ruta = disponibles[nombre]
    try:
        completo = cargar_comparacion(str(ruta), ruta.stat().st_mtime_ns)
    except (OSError, ValueError, RuntimeError):
        st.error("No se pudo leer el informe seleccionado.")
        st.stop()

    requeridas = {"modelo", "log_loss", "sorteos", "top_5", "aciertos_top_5", "empates_top_5", "top_5_sin_empates"}
    if completo.empty or not requeridas.issubset(completo):
        st.error("El informe no contiene todas las métricas necesarias.")
        st.stop()

    resultados = completo
    if "periodo" in completo:
        elegidos = list(completo["periodo"].unique())
        preferido = elegidos.index("Prueba histórica reservada") if "Prueba histórica reservada" in elegidos else 0
        periodo = controles[1].selectbox("Período", elegidos, index=preferido)
        resultados = completo.loc[completo["periodo"] == periodo]
        if periodo == "Validación de desarrollo":
            st.caption("Este período se usó para seleccionar el suavizado.")
        else:
            st.caption("Ajuste fijo antes de la prueba y predicciones a un paso con los resultados ya conocidos.")

    primero = resultados.iloc[0]
    if "primer_sorteo_periodo" in resultados:
        st.caption(
            f"Sorteos #{int(primero['primer_sorteo_periodo'])}–#{int(primero['ultimo_sorteo_periodo'])} · "
            f"{int(primero['sorteos_excluidos']):,} excluidos del conjunto común · "
            f"Markov con previa {primero['previa_markov']} e intensidad {primero['intensidad_markov']}"
        )
    elif "primer_sorteo_validacion" in resultados:
        st.caption(
            f"Validación archivada · sorteos #{int(primero['primer_sorteo_validacion'])}–"
            f"#{int(primero['ultimo_sorteo_validacion'])}"
        )

    mejor = resultados.loc[resultados["log_loss"].idxmin()]
    modelos, sorteos, perdida = st.columns(3)
    modelos.metric("Modelos evaluados", len(resultados))
    sorteos.metric("Sorteos evaluados por modelo", f"{int(mejor['sorteos']):,}")
    perdida.metric("Menor log loss", f"{mejor['log_loss']:.4f}")

    st.subheader("Comparación")
    tamanos = [
        k for k in (3, 5, 10)
        if {f"top_{k}", f"aciertos_top_{k}", f"empates_top_{k}", f"top_{k}_sin_empates"}.issubset(resultados)
    ]
    cantidad = st.radio("Tamaño del ranking", tamanos, index=tamanos.index(5), format_func=lambda k: f"Top {k}",
                        horizontal=True) if len(tamanos) > 1 else 5
    tabla = resultados[[
        "modelo", "log_loss", f"top_{cantidad}", f"aciertos_top_{cantidad}",
        f"empates_top_{cantidad}", f"top_{cantidad}_sin_empates",
    ]].copy()
    tabla.columns = ["Modelo", "Log loss", "Top (%)", "Aciertos", "Empates en el límite", "Top sin empates (%)"]
    st.dataframe(
        tabla, hide_index=True, width="stretch",
        column_config={
            "Log loss": st.column_config.NumberColumn(format="%.4f"),
            "Top (%)": st.column_config.NumberColumn(format="%.2f %%"),
            "Top sin empates (%)": st.column_config.NumberColumn(format="%.2f %%"),
        },
    )

    figura = px.bar(
        resultados.sort_values("log_loss"), x="modelo", y="log_loss", text="log_loss",
        labels={"modelo": "Modelo", "log_loss": "Log loss"},
    )
    figura.update_traces(marker_color="#0f766e", texttemplate="%{text:.4f}", textposition="outside")
    figura.update_layout(
        template="plotly_white", margin=dict(l=25, r=20, t=25, b=30), height=360, yaxis_rangemode="tozero",
    )
    st.plotly_chart(figura, width="stretch")

    with st.expander("Cómo leer las métricas"):
        st.write("Un menor log loss indica mejores probabilidades para los resultados observados. "
                 "La distribución uniforme obtiene un log loss de aproximadamente 4.6052.")
        st.write("La tasa sin empates usa solo los sorteos con un corte definido entre las posiciones k y k+1. "
                 "En la referencia uniforme todos los cortes están empatados.")
        st.write("Una ventaja predictiva requiere evidencia fuera de muestra y replicación temporal.")


HERRAMIENTAS = {
    "Comparación de modelos": mostrar_comparacion,
    "Predictor experimental": mostrar_predictor,
    "Estadística descriptiva": "1_Analisis_Estadistico",
    "Cadenas de Markov": "4_Transiciones",
    "Análisis de aleatoriedad": mostrar_azar,
    "Backtesting": "5_Backtesting",
    "Auditoría prospectiva": "6_Prospectivo",
    "Calidad de datos": "2_Calidad_de_Datos",
}

if fuente_publica() in ("synthetic", "snapshot"):
    del HERRAMIENTAS["Comparación de modelos"]
st.title("Laboratorio")
vista = st.selectbox("Herramienta", list(HERRAMIENTAS))
herramienta = HERRAMIENTAS[vista]
if isinstance(herramienta, str):
    herramienta = import_module(f"dashboard.pages.{herramienta}").mostrar
herramienta()
