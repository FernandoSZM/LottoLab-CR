import pandas as pd
import streamlit as st

from dashboard.components.ui import estado, destacados, estrategia
from dashboard.services.database import prospectivo
from src.runtime import modo


def mostrar():
    st.title("Historial prospectivo")
    st.caption("Pronósticos registrados antes del sorteo y evaluados con resultados oficiales.")

    if modo() == "demo":
        st.info("La auditoría requiere el registro prospectivo local. Esta vista de solo lectura no consulta ese registro.")
        return
    try:
        agenda, historial, resumen = prospectivo()
    except Exception:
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
            "Estrategia": estrategia(fila),
            "Evaluadas": fila["evaluadas"], "Aciertos": fila["top_5"], "Tasa": fila["tasa_top_5"],
        }
        for fila in resumen
    ]), column_config={"Tasa": st.column_config.NumberColumn(format="percent")},
        hide_index=True, width="stretch")

    st.subheader("Predicciones recientes")
    st.dataframe(pd.DataFrame([
        {
            "Sorteo (Costa Rica)": f"{fila['target_local']:%d/%m/%Y %H:%M:%S}",
            "Estrategia": estrategia(fila),
            "Top 5": destacados(fila),
            "Ganador oficial": fila["winner"], "Estado": estado(fila), "Detalle": fila.get("detail"),
        }
        for fila in historial
    ]), hide_index=True, width="stretch")


if __name__ == "__main__":
    mostrar()
