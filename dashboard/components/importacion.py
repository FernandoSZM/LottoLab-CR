import csv
from datetime import datetime
from src.data_validator import COSTA_RICA
from src.runtime import fuente_publica

import streamlit as st

from dashboard.services import manual


def mostrar_importacion():
    if not manual.configurado():
        return
    if not getattr(st.user, "is_logged_in", False):
        if st.button("Acceso administrativo"):
            st.login()
        return
    if st.button("Cerrar sesión"):
        st.logout()
    if not manual.autorizado():
        return
    with st.expander("Importar resultados oficiales"):
        st.caption("CSV UTF-8 · Hora de Costa Rica · Solo se añaden sorteos consecutivos al final del historial.")
        st.code("sorteo,fecha,hora,numero,procedencia")
        st.caption("Fecha AAAA-MM-DD · Hora HH:MM:SS · Procedencia mediante URL HTTPS")
        with st.form("importar_csv", clear_on_submit=True):
            archivo = st.file_uploader("Resultados", type="csv")
            permiso = st.checkbox("Verifiqué la fuente y el permiso de publicación de estos resultados oficiales.")
            enviar = st.form_submit_button("Importar resultados")
        if enviar:
            if not archivo or not permiso:
                st.warning("Selecciona el archivo y confirma la procedencia.")
            else:
                try:
                    total = manual.importar(archivo.getvalue())
                except (ValueError, csv.Error, OverflowError):
                    st.error("Lote rechazado. Revisa formato, fechas, fuente, duplicados y continuidad.")
                else:
                    st.success(f"Se incorporaron {total} resultados.")
        datos = manual.registros(respaldo=True) if fuente_publica() == "manual" else None
        if datos is not None and not datos.empty:
            st.download_button("Descargar respaldo CSV", datos.to_csv(index=False).encode(),
                               "historial_manual.csv", "text/csv", on_click="ignore")
    from dashboard.services.database import cargar_sorteos
    datos = cargar_sorteos()
    if datos.empty:
        return
    with st.expander("Acreditar el último resultado manualmente"):
        st.caption("Contrasta la publicación oficial y el turno siguiente. Horas de Costa Rica. "
                   "Esta constancia administrativa no registra predicciones prospectivas.")
        with st.form("acreditacion", clear_on_submit=True):
            sorteo = st.number_input("Último ID publicado", min_value=1, step=1)
            numero = st.text_input("Ganador publicado (dos cifras)")
            fecha = st.text_input("Sorteo realizado (AAAA-MM-DD HH:MM:SS)")
            proximo = st.text_input("Turno consecutivo confirmado (AAAA-MM-DD HH:MM)")
            fuente = st.text_input("URL oficial JPS")
            archivo = st.file_uploader("Evidencia del resultado y calendario", type=["pdf", "png", "jpg", "html"])
            revisado = st.checkbox("Verifiqué que no faltan resultados y confirmé el horario siguiente.")
            if st.form_submit_button("Guardar acreditación"):
                try:
                    if not revisado or not archivo:
                        raise ValueError
                    manual.acreditar(datos, sorteo, numero,
                        datetime.strptime(fecha, "%Y-%m-%d %H:%M:%S").replace(tzinfo=COSTA_RICA),
                        datetime.strptime(proximo, "%Y-%m-%d %H:%M").replace(tzinfo=COSTA_RICA),
                        fuente, archivo.getvalue())
                except (ValueError, OverflowError):
                    st.error("No se pudo acreditar el corte. Revisa los datos, la evidencia y el margen de 15 minutos.")
                else:
                    st.success("Acreditación manual guardada por un máximo de cinco minutos.")
