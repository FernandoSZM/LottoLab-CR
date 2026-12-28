import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.analysis.randomness import CODIFICACIONES, FAMILIAS
from src.analysis.randomness_storage import DIRECTORIO_AZAR, cargar_azar, resumir_azar


VARIABLES = {"numero": "Número completo", "decena": "Decena", "terminacion": "Terminación"}


@st.cache_data(show_spinner=False, max_entries=4)
def _cargar(ruta):
    return cargar_azar(ruta)


def _tabla(pruebas, extras=()):
    columnas = {
        "tecnica": "Técnica", "variable": "Variable", "contraste": "Contraste",
        "n": "Muestra", "efecto": "Efecto", "unidad": "Unidad del efecto", "p": "p",
        "p_ajustado": "p Holm", "estabilidad": "Estabilidad", "clasificacion": "Clasificación",
    }
    columnas.update(extras)
    st.dataframe(pruebas.sort_values(["p_ajustado", "p"])[list(columnas)].rename(columns=columnas),
                 hide_index=True, width="stretch")


def _informe(resultado):
    pruebas = resultado.pruebas
    alpha = resultado.metadatos["configuracion"]["alpha"]
    evaluables = pruebas["p"].notna()
    umbral = pruebas["p_ajustado"].le(alpha)
    izquierda, derecha = st.columns(2)
    izquierda.metric("Contrastes evaluables", f"{evaluables.sum():,}")
    derecha.metric("Contrastes que pasan Holm", int(umbral.sum()))
    st.caption("Holm se aplica dentro de cada familia. La estabilidad usa dos mitades del mismo historial explorado.")
    opciones = {"Todas": "Todas", **{clave: etiqueta for clave, (_, etiqueta) in FAMILIAS.items()}}
    familia = st.selectbox("Familia", list(opciones), format_func=opciones.get)
    if familia != "Todas":
        pruebas = pruebas.loc[pruebas["familia"] == familia]
    _tabla(pruebas, {
        "hipotesis": "Hipótesis", "efecto_mitad_1": "Efecto 1.ª mitad", "p_mitad_1": "p 1.ª mitad",
        "efecto_mitad_2": "Efecto 2.ª mitad", "p_mitad_2": "p 2.ª mitad",
    })
    st.download_button("Descargar informe resumido", resumir_azar(resultado), file_name="informe_azar.md",
                       mime="text/markdown", on_click="ignore")


def _orden_temporal(resultado):
    pruebas = resultado.pruebas
    tecnica = st.radio("Prueba", ("Autocorrelación", "Entropía e información mutua", "Rachas"), horizontal=True)
    if tecnica == "Rachas":
        st.caption("Se compara cada categoría con su complemento. Las rachas se reinician en cada corte.")
        _tabla(pruebas.loc[pruebas["familia"] == "rachas"], {
            "rachas_observadas": "Rachas observadas", "rachas_esperadas": "Rachas esperadas", "estadistico": "z",
        })
        return
    if tecnica == "Autocorrelación":
        acf = pruebas.loc[pruebas["familia"] == "acf"]
        variable = st.selectbox("Serie", acf["variable"].unique(), format_func=lambda v: VARIABLES.get(v, v))
        datos = acf.loc[acf["variable"] == variable]
        figura = go.Figure()
        figura.add_scatter(x=datos["retardo"], y=datos["referencia_inf"], line_width=0, showlegend=False)
        figura.add_scatter(x=datos["retardo"], y=datos["referencia_sup"], line_width=0, fill="tonexty",
                           name="Banda puntual", fillcolor="rgba(15,118,110,0.16)", hoverinfo="skip")
        figura.add_scatter(x=datos["retardo"], y=datos["efecto"], mode="lines+markers",
                           marker_color="#0f766e", name="ACF")
        figura.add_hline(y=0, line_color="#687783")
        figura.update_layout(xaxis_title="Retardo (sorteos consecutivos)", yaxis_title="Autocorrelación")
        st.plotly_chart(figura, width="stretch")
        st.caption("La banda es puntual y aproximada. Ljung–Box contrasta varios retardos en conjunto.")
        _tabla(pruebas.loc[pruebas["familia"].eq("ljung_box") & pruebas["variable"].eq(variable)])
        return
    variable = st.selectbox("Codificación", list(CODIFICACIONES), format_func=VARIABLES.get)
    datos = pruebas.loc[pruebas["variable"].eq(variable)]
    entropia = datos.loc[datos["familia"].eq("entropia")]
    _tabla(entropia, {"entropia_bits": "Shannon (bits)", "entropia_maxima_bits": "Máxima (bits)",
                     "entropia_normalizada": "Normalizada", "entropia_miller_madow_bits": "Corregida (bits)"})
    mutua = datos.loc[datos["familia"].eq("informacion_mutua")].sort_values("retardo")
    if not mutua.empty:
        figura = px.line(
            mutua, x="retardo", y="efecto", markers=True,
            labels={"retardo": "Retardo (sorteos consecutivos)", "efecto": "Información sobre el nulo (bits)"},
        )
        figura.add_hline(y=0, line_dash="dot")
        st.plotly_chart(figura, width="stretch")
        st.caption("El efecto es la información mutua menos su media permutada. Puede quedar por debajo de cero.")
        _tabla(mutua, {"estadistico": "IM observada (bits)", "im_nula_media_bits": "IM nula (bits)",
                       "entropia_condicional_corregida_bits": "Entropía condicional corregida (bits)"})


def _transiciones(resultado):
    datos = resultado.transiciones
    variante = st.selectbox("Transición", datos["transicion"].unique())
    medidas = {"probabilidad": "Probabilidad condicional", "conteo": "Conteo observado", "esperado": "Conteo esperado"}
    medida = st.radio("Contenido de cada celda", list(medidas), format_func=medidas.get, horizontal=True)
    celdas = datos.loc[datos["transicion"].eq(variante)]
    matriz = celdas.pivot(index="origen", columns="destino", values=medida)
    figura = px.imshow(matriz, color_continuous_scale="Teal", text_auto=".1%" if medida == "probabilidad" else ".1f",
                       labels={"x": "Categoría siguiente", "y": "Categoría anterior", "color": medidas[medida]})
    figura.update_xaxes(dtick=1)
    figura.update_yaxes(dtick=1)
    st.plotly_chart(figura, width="stretch")
    st.caption("El conteo esperado usa los márgenes bajo independencia. Una fila sin transiciones carece de probabilidad.")
    _tabla(resultado.pruebas.loc[resultado.pruebas["familia"].eq("transiciones")])


def _tiempo(resultado):
    opcion = st.radio("Vista temporal", ("Calendario", "Ventanas móviles", "Espectro"), horizontal=True)
    variable = st.selectbox("Variable", list(CODIFICACIONES), format_func=VARIABLES.get)
    pruebas = resultado.pruebas.loc[resultado.pruebas["variable"].eq(variable)]
    if opcion == "Calendario":
        agrupacion = st.selectbox("Agrupar por", resultado.calendario["agrupacion"].unique())
        datos = resultado.calendario.query("agrupacion == @agrupacion and variable == @variable")
        figura = px.line(datos, x="categoria", y="probabilidad", color="grupo",
                         labels={"categoria": "Categoría", "probabilidad": "Frecuencia relativa", "grupo": agrupacion})
        figura.update_yaxes(tickformat=".0%")
        st.plotly_chart(figura, width="stretch")
        _tabla(pruebas.loc[pruebas["contraste"].eq(agrupacion)])
        st.dataframe(datos[["grupo", "n", "distancia_vs_resto"]].drop_duplicates().rename(columns={
            "grupo": agrupacion, "n": "Sorteos", "distancia_vs_resto": "Jensen–Shannon frente al resto",
        }), hide_index=True)
    elif opcion == "Ventanas móviles":
        datos = resultado.ventanas.loc[resultado.ventanas["variable"].eq(variable)]
        if datos.empty:
            st.info("Se requieren dos ventanas completas dentro de un tramo consecutivo.")
            return
        ancho = st.selectbox("Sorteos por ventana", sorted(datos["ventana"].unique()))
        datos = datos.loc[datos["ventana"].eq(ancho)]
        figura = px.line(datos, x="instante", y="distancia", line_group="tramo", hover_data=["sorteo"],
                         labels={"instante": "Corte entre ventanas", "distancia": "Distancia Jensen–Shannon"})
        figura.add_hline(y=datos["referencia_sup"].iloc[0], line_dash="dot", annotation_text="Máximo bajo el nulo")
        st.plotly_chart(figura, width="stretch")
        st.caption("Cada punto compara dos ventanas contiguas. La línea de referencia usa el máximo de cada permutación.")
        _tabla(pruebas.loc[pruebas["familia"].eq("ventanas")], {"sorteo_cambio": "Sorteo del máximo"})
    else:
        eje = st.radio("Unidad del período", ("Sorteos", "Días"), horizontal=True)
        datos = resultado.espectro.query("variable == @variable and eje == @eje")
        if datos.empty:
            st.info("La serie carece de variación o de suficientes sorteos para este espectro.")
            return
        st.caption("En sorteos se usa el tramo consecutivo más largo. En días se usan los instantes reales con Lomb–Scargle.")
        figura = px.line(datos, x="periodo", y="potencia", log_x=True,
                         labels={"periodo": f"Período ({eje.lower()})", "potencia": "Potencia normalizada"})
        st.plotly_chart(figura, width="stretch")
        _tabla(pruebas.loc[pruebas["familia"].eq("espectro") & pruebas["contraste"].eq(eje)],
               {"periodo_pico": "Período del pico"})


def mostrar_azar():
    from src.runtime import modo
    if modo() == "demo":
        st.info("Sin informe público de aleatoriedad. Los análisis locales permanecen privados.")
        return
    st.caption("Explora el orden, la distribución y la estabilidad de los ganadores en el historial local.")
    ejecuciones = sorted(DIRECTORIO_AZAR.glob("*/metadatos.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    if not ejecuciones:
        st.info("Genera un informe a partir del CSV y de la auditoría local para explorar sus resultados.")
        st.code("python -m scripts.analizar_azar", language="bash")
        return
    seleccion = st.selectbox("Ejecución", ejecuciones,
                             format_func=lambda p: f"{pd.Timestamp(p.stat().st_mtime, unit='s', tz='UTC').tz_convert('America/Costa_Rica'):%Y-%m-%d %H:%M} · {p.parent.name[:8]}")
    try:
        resultado = _cargar(seleccion.parent)
    except (OSError, ValueError, KeyError):
        st.error("No se pudo leer la ejecución seleccionada.")
        return
    datos = resultado.metadatos
    st.caption(f"{datos['validos']:,} sorteos válidos de {datos['filas']:,} · "
               f"{len(datos['longitudes_tramos'])} tramos consecutivos · {datos['segundos_analisis']:.1f} s")
    vista = st.radio("Explorar", ("Hallazgos", "Orden y entropía", "Transiciones", "Cambios y periodicidad"),
                    horizontal=True)
    if vista == "Hallazgos":
        _informe(resultado)
    elif vista == "Orden y entropía":
        _orden_temporal(resultado)
    elif vista == "Transiciones":
        _transiciones(resultado)
    else:
        _tiempo(resultado)
