"""Único punto de entrada de LottoLab CR."""
import sys
from pathlib import Path

import streamlit as st

RAIZ = str(Path(__file__).resolve().parents[1])
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from dashboard.components.ui import cabecera
from dashboard.services.database import snapshot
from src.runtime import fuente_publica, intervalo_publico, modo

st.set_page_config(page_title="LottoLab CR", page_icon=":material/analytics:", layout="wide")
try:
    entorno = modo()
    origen = fuente_publica()
    if origen == "jps":
        intervalo_publico()
except ValueError:
    st.error("Configuración inválida. Revisa LOTTO_MODE, la fuente de datos y su intervalo.")
    st.stop()

pagina = st.navigation([
    st.Page("pages/inicio.py", title="Inicio", icon=":material/home:", default=True),
    st.Page("pages/historial.py", title="Historial", icon=":material/history:", url_path="historial"),
    st.Page("pages/rendimiento.py", title="Rendimiento", icon=":material/monitoring:", url_path="rendimiento"),
    st.Page("pages/3_Laboratorio.py", title="Laboratorio", icon=":material/science:", url_path="laboratorio"),
], position="top")

fuente = "Entorno local"
if origen == "jps":
    fuente = "Resultados JPS · Solo lectura"
elif origen == "manual":
    fuente = "Historial manual · Sin verificación en vivo"
elif entorno == "demo":
    try:
        fuente = "Datos sintéticos" if snapshot()[1]["sintetico"] else "Corte histórico"
    except Exception:
        cabecera("Solo lectura")
        st.error("El archivo histórico falta o no pasó la validación. Revisa el archivo de datos configurado.")
        st.stop()
    fuente += " · Solo lectura"

with st.container(horizontal_alignment="center"), st.container(width=1120):
    cabecera(fuente)
    try:
        pagina.run()
    except Exception:
        st.error("No pudimos abrir esta sección. Comprueba la disponibilidad y el formato de los datos.")
