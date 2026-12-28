import pandas as pd
import streamlit as st

from dashboard.components.ui import destacados, estado, estrategia, predicciones_registradas, vacio

st.title("Historial")
st.caption("Predicciones prospectivas registradas antes del sorteo · Hora de Costa Rica")
filas = predicciones_registradas()
if not filas:
    vacio("Aún no hay predicciones registradas",
          "Aquí podrás consultar los números destacados, la confirmación y el resultado oficial de cada sorteo.")
    st.stop()

a, b = st.columns(2)
filtro = a.selectbox("Estado", ["Todos", *sorted({estado(f) for f in filas})])
modelo = b.selectbox("Estrategia", ["Todas", *sorted({estrategia(f) for f in filas})])
filas = [f for f in filas if (filtro == "Todos" or estado(f) == filtro)
         and (modelo == "Todas" or estrategia(f) == modelo)]
if not filas:
    st.info("No hay registros con estos filtros.")
    st.stop()

paginas = (len(filas) + 19) // 20
pagina = st.selectbox("Página", range(1, paginas + 1), format_func=lambda n: f"{n} de {paginas}",
                      key=f"pagina_{filtro}_{modelo}") if paginas > 1 else 1
st.caption(f"{len(filas)} registros · Solo los evaluados cuentan para el rendimiento.")
st.dataframe(pd.DataFrame([{
    "Sorteo": f"#{fila['expected_draw_id']}", "Fecha y hora": f"{fila['target_local']:%d/%m/%Y %H:%M}",
    "Top 5": destacados(fila), "Resultado oficial": fila["winner"] or "—",
    "Estado": estado(fila), "Estrategia": estrategia(fila),
} for fila in filas[(pagina - 1) * 20:pagina * 20]]), hide_index=True, width="stretch")
