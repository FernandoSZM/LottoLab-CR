import pandas as pd
import plotly.express as px
import streamlit as st

from dashboard.components.ui import estrategia, predicciones_registradas, vacio
from dashboard.services.database import simulacion
from src.snapshot import por_mes

st.title("Rendimiento")
st.caption("Un acierto significa que el resultado estuvo entre los cinco números destacados.")
vista = st.segmented_control("Origen", ["Simulación histórica", "Prospectivo real"],
                             default="Simulación histórica", required=True)
if vista == "Simulación histórica":
    st.subheader("Simulación histórica · Top 5")
    st.write("Se reconstruye cada estimación usando solo resultados anteriores. "
             "Los sorteos ya habían ocurrido al hacer el análisis.")
    serie, origen = simulacion()
    if not serie:
        vacio("Sin simulaciones disponibles", "Aquí aparecerá el informe de backtesting de Markov.")
        st.stop()
    st.caption(f"{origen} · Markov")
else:
    st.subheader("Prospectivo real · Top 5")
    st.write("Solo se cuentan predicciones confirmadas antes del sorteo y evaluadas con el resultado oficial.")
    filas = predicciones_registradas()
    evaluadas = [f for f in filas if f["status"] == "evaluado"]
    if not evaluadas:
        vacio("Aún no hay predicciones evaluadas", "Los resultados aparecerán después de la primera evaluación oficial.")
        st.stop()
    opciones = sorted({estrategia(f) for f in evaluadas})
    modelo = st.selectbox("Estrategia", opciones)
    serie = por_mes(pd.DataFrame([{"fecha": f["target_local"], "acierto_top_5": f["hit_top_5"]}
                                 for f in evaluadas if estrategia(f) == modelo]))

datos = pd.DataFrame(serie, columns=["Mes", "Evaluadas", "Aciertos"])
n = int(datos["Evaluadas"].sum())
aciertos = int(datos["Aciertos"].sum())
a, b, c, d = st.columns(4)
a.metric("Predicciones evaluadas", f"{n:,}")
b.metric("Aciertos", aciertos)
c.metric("Fallos", n - aciertos)
d.metric("Porcentaje de acierto", f"{aciertos / n:.2%}")
st.subheader("Evolución acumulada")
datos["Tasa"] = datos["Aciertos"].cumsum() / datos["Evaluadas"].cumsum()
fig = px.line(datos, x="Mes", y="Tasa", markers=True, color_discrete_sequence=["#08746b"],
              hover_data={"Tasa": ":.2%"})
fig.add_hline(y=.05, line_dash="dot", line_color="#82653b", annotation_text="Azar · 5 %")
fig.update_yaxes(tickformat=".1%", rangemode="tozero", title=None)
fig.update_xaxes(type="category", title=None)
fig.update_layout(height=320, margin=dict(t=30, l=10, r=10, b=10))
st.plotly_chart(fig, width="stretch")
st.caption("Al elegir cinco números de cien al azar, la tasa esperada es del 5 %. "
           "Una diferencia observada por sí sola no demuestra ventaja predictiva.")
