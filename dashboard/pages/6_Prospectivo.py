import pandas as pd
import psycopg
import streamlit as st

from src.db_loader import DatabaseConfigError
from src.prediction.frequencies import ESTRATEGIAS_RAPIDAS
from src.prospective.service import panel
from services.database import connect_db


st.set_page_config(page_title="Prospectivo | LottoLab CR", layout="wide")
st.title("Historial prospectivo")
st.caption("Pronósticos registrados antes del sorteo y evaluados con resultados oficiales.")

try:
    with connect_db() as conn:
        agenda, historial, resumen = panel(conn)
except (psycopg.Error, DatabaseConfigError):
    st.error("El historial prospectivo no está disponible en este momento.")
    st.stop()

if agenda is None:
    st.warning("Migración prospectiva pendiente. El registro aún no está instalado.")
    st.stop()
if agenda.get("current_slot"):
    st.success(f"Calendario verificado · sorteo {agenda['expected_draw_id']} · "
               f"{agenda['target_local']:%d/%m/%Y %H:%M} (Costa Rica)")
    st.caption(f"Verificación vigente hasta {agenda['valid_until']:%H:%M:%S} UTC. "
               "La generación vuelve a consultar JPS.")
    if agenda["special_time"]:
        st.info("Horario distinto de los observados el día anterior.")
elif agenda:
    st.warning("Generación bloqueada. Revalide el calendario y el margen de 15 minutos.")
else:
    st.info("Sin calendario vigente para el último resultado. Sincronice y verifique la programación.")
if not historial:
    st.info("Aún no hay predicciones prospectivas registradas.")
    st.stop()

izquierda, derecha = st.columns(2)
izquierda.metric("Predicciones evaluadas", sum(fila["evaluadas"] for fila in resumen))
derecha.metric("Referencia teórica Top 5", "5 %")

st.subheader("Rendimiento Top 5")
st.dataframe(pd.DataFrame([
    {
        "Estrategia": ESTRATEGIAS_RAPIDAS.get(fila["strategy"], fila["strategy"]),
        "Evaluadas": fila["evaluadas"], "Aciertos": fila["top_5"], "Tasa": fila["tasa_top_5"],
    }
    for fila in resumen
]), column_config={"Tasa": st.column_config.NumberColumn(format="percent")},
    hide_index=True, width="stretch")

def estado(fila):
    if fila["status"] == "evaluado":
        return "Evaluado · Acierto" if fila["hit_top_5"] else "Evaluado · Fallo"
    return {"sin_acreditacion": "Sin acreditación · excluido",
            "confirmado": "Confirmado · espera resultado",
            "pendiente": "Pendiente de confirmación"}.get(fila["status"], fila["status"].capitalize())

st.subheader("Predicciones recientes")
st.dataframe(pd.DataFrame([
    {
        "Sorteo (Costa Rica)": f"{fila['target_local']:%d/%m/%Y %H:%M:%S}",
        "Estrategia": ESTRATEGIAS_RAPIDAS.get(fila["strategy"], fila["strategy"]),
        "Top 5": " · ".join(f"{numero:02d}" for numero in fila["top_5"]),
        "Ganador oficial": fila["winner"], "Estado": estado(fila), "Detalle": fila.get("detail"),
    }
    for fila in historial
]), hide_index=True, width="stretch")
