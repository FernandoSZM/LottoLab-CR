import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.services import database
from src.runtime import modo, exigir_local
from src.prediction.backtest_metrics import TOPS, resumir_backtesting, series_rendimiento
from src.prediction.backtest_storage import (
    COLUMNAS_PROBABILIDAD, DIRECTORIO_BACKTESTING, cargar_backtesting, guardar_backtesting,
)
from src.prediction.backtesting import ESTRATEGIAS, RAPIDAS, ConfiguracionBacktest, simular_backtesting
from src.prediction.configuration import PERFILES_BACKTESTING


@st.cache_data(show_spinner=False, max_entries=4)
def resumenes(ejecucion, _historial):
    grupos = _historial.assign(anio=_historial["fecha"].dt.year, horario=_historial["hora"].str[:5])
    return (
        resumir_backtesting(_historial),
        resumir_backtesting(grupos, por=("anio",)),
        resumir_backtesting(grupos, por=("horario",)),
    )


def tabla_resumen(resumen, top, grupo=None):
    tabla = pd.DataFrame({
        "Estrategia": resumen["estrategia"].map(ESTRATEGIAS),
        "Aciertos": resumen[f"aciertos_top_{top}"],
        "Fallos": resumen[f"fallos_top_{top}"],
        "Tasa": resumen[f"tasa_top_{top}"],
        "IC 95 %": [
            f"{a:.2%}–{b:.2%}"
            for a, b in zip(resumen[f"ic95_inf_top_{top}"], resumen[f"ic95_sup_top_{top}"])
        ],
        "Empates": resumen[f"empates_top_{top}"],
        "Tasa con desempate aleatorio": resumen[f"esperado_top_{top}"],
        "Δ tasa vs. uniforme observada (pp)": 100 * resumen[f"delta_tasa_top_{top}"],
        "Δ tasa vs. K/100 (pp)": 100 * resumen[f"delta_tasa_vs_teorico_top_{top}"],
        "Δ tasa aleatoria vs. uniforme observada (pp)": 100 * resumen[f"delta_esperado_top_{top}"],
        "Δ tasa aleatoria vs. K/100 (pp)": 100 * resumen[f"delta_esperado_vs_teorico_top_{top}"],
        "Δ relativo vs. uniforme observada": resumen[f"relativa_tasa_top_{top}"],
        "Log loss": resumen["log_loss"],
        "Brier": resumen["brier"],
        "Racha de aciertos": resumen[f"racha_aciertos_top_{top}"],
        "Racha de fallos": resumen[f"racha_fallos_top_{top}"],
    })
    if grupo:
        tabla.insert(0, "Año" if grupo == "anio" else "Horario", resumen[grupo])
    formatear = st.column_config.NumberColumn
    st.dataframe(
        tabla, hide_index=True, width="stretch",
        column_config={
            "Tasa": formatear(format="percent"),
            "Tasa con desempate aleatorio": formatear(format="percent"),
            "Δ relativo vs. uniforme observada": formatear(format="percent"),
            **{col: formatear(format="%+.2f") for col in tabla if col.endswith("(pp)")},
            "Log loss": formatear(format="%.4f"), "Brier": formatear(format="%.5f"),
        },
    )


def graficar_series(historial, top):
    tipo = st.radio("Desempate de las curvas", ("Aleatorio (esperanza)", "Número ascendente"), horizontal=True)
    ventana = st.number_input("Predicciones por ventana móvil", min_value=2, value=250, step=10)
    series = series_rendimiento(historial, top=top, ventana=ventana)
    series["Modelo"] = series["estrategia"].map(ESTRATEGIAS)
    series["Instante"] = series["fecha"] + pd.to_timedelta(series["hora"])
    for columna, titulo in (("acumulada", "Tasa acumulada"), ("movil", "Tasa por ventana móvil")):
        if tipo == "Aleatorio (esperanza)":
            columna += "_aleatoria"
        st.subheader(titulo)
        if not series[columna].notna().any():
            st.info("La ejecución tiene menos predicciones por estrategia que la ventana elegida.")
            continue
        figura = px.line(
            series, x="Instante", y=columna, color="Modelo", hover_data=["sorteo"],
            color_discrete_sequence=px.colors.qualitative.Safe,
            labels={columna: f"Tasa Top {top}", "Instante": "Fecha del sorteo", "sorteo": "Sorteo"},
        )
        figura.add_hline(y=top / 100, line_dash="dash", line_color="#0f766e",
                        annotation_text=f"K/100 · {top} %")
        figura.update_layout(template="plotly_white", height=370, margin=dict(l=18, r=18, t=20, b=12))
        figura.update_yaxes(tickformat=".0%")
        st.plotly_chart(figura, width="stretch")


def mostrar_historial(historial, probabilidades, ejecucion):
    st.subheader("Historial individual · Top 5")
    primera = historial["fecha"].min().date()
    ultima = historial["fecha"].max().date()
    estrategias = historial["estrategia"].unique().tolist()
    fechas, modelos, horas, resultado = st.columns(4)
    intervalo = fechas.date_input("Fecha", (primera, ultima), min_value=primera, max_value=ultima,
                                  key=f"backtest_fechas_{ejecucion}")
    modelos_elegidos = modelos.multiselect("Modelo", estrategias, format_func=ESTRATEGIAS.get,
                                          key=f"backtest_modelos_{ejecucion}")
    horarios = historial["hora"].str[:5]
    horario = horas.selectbox("Horario", ["Todos", *sorted(horarios.unique())])
    filtro = resultado.selectbox("Resultado Top 5", ["Todos", "Aciertos", "Fallos"])
    if len(intervalo) != 2:
        st.info("Elige las dos fechas del filtro.")
        return
    mascara = historial["fecha"].between(*map(pd.Timestamp, intervalo))
    if modelos_elegidos:
        mascara &= historial["estrategia"].isin(modelos_elegidos)
    if horario != "Todos":
        mascara &= horarios == horario
    if filtro != "Todos":
        mascara &= historial["acierto_top_5"] == (filtro == "Aciertos")
    seleccion = historial.loc[mascara].sort_values(["fecha", "hora", "sorteo"], ascending=False)
    if seleccion.empty:
        st.info("No hay predicciones con estos filtros.")
        return
    paginas = (len(seleccion) + 49) // 50
    st.caption(f"{len(seleccion):,} predicciones con estos filtros · {paginas} páginas")
    pagina = st.number_input("Página", 1, paginas, 1, key=f"backtest_pagina_{ejecucion}_{paginas}")
    bloque = seleccion.iloc[(pagina - 1) * 50:pagina * 50]
    tabla = pd.DataFrame({
        "Sorteo": bloque["sorteo"], "Fecha": bloque["fecha"].dt.date, "Hora": bloque["hora"],
        "Estrategia": bloque["estrategia"].map(ESTRATEGIAS),
        "Cinco estimados": bloque["top_5"].str.replace(" ", " · "),
        "Ganador": bloque["ganador"], "Posición": bloque["posicion_ganador"],
        "Resultado": bloque["acierto_top_5"].map({True: "✓ Acierto", False: "– Fallo"}),
    })
    st.dataframe(tabla, hide_index=True, width="stretch")
    incluir_probabilidades = st.checkbox("Incluir las 100 probabilidades en el CSV")

    def exportar():
        exportacion = seleccion
        if incluir_probabilidades:
            distribuciones = pd.DataFrame(
                probabilidades[seleccion.index], index=seleccion.index, columns=COLUMNAS_PROBABILIDAD,
            )
            exportacion = pd.concat([seleccion, distribuciones], axis=1)
        return exportacion.to_csv(index=False).encode("utf-8")

    st.download_button(
        "Exportar historial filtrado", data=exportar,
        file_name=f"backtesting_{ejecucion}.csv", mime="text/csv", on_click="ignore",
    )


def mostrar():
    st.title("Backtesting")
    st.caption("Simula predicciones a un paso sobre sorteos históricos. Experimento retrospectivo.")

    if modo() == "demo":
        serie, _ = database.simulacion()
        if serie:
            st.subheader("Informe precalculado · Markov · Top 5")
            st.caption("Perfil del predictor · 500 sorteos iniciales · Desempate por número ascendente")
            tabla = pd.DataFrame(serie, columns=["Mes", "Evaluadas", "Aciertos"])
            tabla["Fallos"] = tabla.Evaluadas - tabla.Aciertos
            tabla["Tasa"] = tabla.Aciertos / tabla.Evaluadas
            st.dataframe(tabla, hide_index=True, column_config={"Tasa": st.column_config.NumberColumn(format="percent")})
        else:
            st.info("Sin objetivos evaluables para este corte.")
        return

    exigir_local()
    nueva, guardada = st.tabs(["Nueva simulación", "Ejecuciones guardadas"])
    with nueva:
        with st.form("configuracion_backtesting"):
            elegidas = st.multiselect(
                "Estrategias", list(ESTRATEGIAS), default=list(RAPIDAS), format_func=ESTRATEGIAS.get,
                help="La referencia uniforme se incluye en todas las comparaciones.",
            )
            c1, c2, c3, c4 = st.columns(4)
            inicio = c1.number_input("Sorteos de entrenamiento inicial", min_value=0, value=500)
            frecuencia = c2.number_input("Reentrenar ML cada", min_value=1, value=100,
                                        help="Sorteos observados entre ajustes de logística y árboles.")
            desde = c3.date_input("Evaluar desde", value=None)
            hasta = c4.date_input("Evaluar hasta", value=None)
            perfil = st.selectbox("Perfil de parámetros", list(PERFILES_BACKTESTING), format_func={
                "predictor": "Predictor (Markov 300, logística C=0,00001)",
                "historico": "Walk-forward original (Markov 100, logística C=0,01)",
            }.get)
            st.caption("Los modelos costosos pueden tardar varios minutos en recorridos largos.")
            ejecutar = st.form_submit_button("Ejecutar simulación", type="primary")
        if ejecutar:
            barra = st.progress(0.0, text="Procesando sorteos en orden cronológico…")
            try:
                resultado = simular_backtesting(
                    database.cargar_sorteos(), ConfiguracionBacktest(tuple(elegidas), inicio, frecuencia, desde, hasta, perfil),
                    progreso=barra.progress,
                )
                st.session_state["backtesting_actual"] = resultado
                guardar_backtesting(resultado)
            except Exception:
                st.error("La simulación no pudo completarse.")
            finally:
                barra.empty()

    with guardada:
        ejecuciones = sorted(
            (ruta for ruta in DIRECTORIO_BACKTESTING.glob("*/metadatos.json")),
            key=lambda ruta: ruta.stat().st_mtime_ns, reverse=True,
        )
        if ejecuciones:
            elegida = st.selectbox("Ejecución", [ruta.parent.name for ruta in ejecuciones])
            if st.button("Abrir ejecución"):
                try:
                    st.session_state["backtesting_actual"] = cargar_backtesting(DIRECTORIO_BACKTESTING / elegida)
                except (KeyError, ValueError, OSError):
                    st.error("No se pudo leer la ejecución seleccionada.")
        else:
            st.caption("Las simulaciones guardadas en este equipo aparecerán aquí.")

    actual = st.session_state.get("backtesting_actual")
    if actual is None:
        st.stop()

    ejecucion = actual.metadatos["ejecucion"]
    historial = actual.historial
    st.divider()
    perfil = actual.metadatos.get("configuracion", {}).get("perfil", "histórico archivado")
    st.caption(f"Ejecución {ejecucion[:8]} · Perfil {perfil} · "
               f"{actual.metadatos['segundos_simulacion']:.2f} s de simulación")
    with st.expander(f"Exclusiones del período · {len(actual.exclusiones):,}"):
        if actual.exclusiones.empty:
            st.caption("Todos los sorteos del período fueron evaluables.")
        else:
            st.dataframe(actual.exclusiones.groupby("motivo").size().rename("Sorteos"), width="stretch")
    if historial.empty:
        st.warning("El período seleccionado carece de objetivos evaluables.")
        st.stop()

    top = st.radio("Ranking para comparación y gráficos", TOPS, index=2, format_func=lambda n: f"Top {n}",
                   horizontal=True)
    resumen, por_anio, por_horario = resumenes(ejecucion, historial)
    comparacion, rendimiento, predicciones = st.tabs(["Comparación", "Rendimiento", "Historial"])
    with comparacion:
        st.subheader("Aciertos y fallos")
        st.caption(f"{resumen['predicciones'].iloc[0]:,} sorteos comunes por estrategia.")
        tabla_resumen(resumen, top)
        st.caption("Wilson al 95 % supone aciertos binarios independientes y de probabilidad constante. "
                   "Aplica a la tasa con desempate por número ascendente. La tasa con desempate aleatorio "
                   "reparte proporcionalmente las plazas del corte. K/100 es la probabilidad teórica.")
        with st.expander("Resultados por año y horario"):
            desglose = st.radio("Agrupar por", ("Año", "Horario"), horizontal=True)
            tabla_resumen(por_anio if desglose == "Año" else por_horario, top, "anio" if desglose == "Año" else "horario")
    with rendimiento:
        graficar_series(historial, top)
    with predicciones:
        mostrar_historial(historial, actual.probabilidades, ejecucion)


if __name__ == "__main__":
    mostrar()
