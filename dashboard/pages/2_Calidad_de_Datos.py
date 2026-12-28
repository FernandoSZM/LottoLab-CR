
import streamlit as st

from dashboard.services import database
from src.jps_client import HISTORICAL_URL
from src.public_results import MINIMO
from src.runtime import fuente_publica, intervalo_publico


def mostrar():
    st.title("Calidad de datos")
    st.caption(
        "Auditoría de integridad y consistencia "
        "de los sorteos históricos"
    )

    if fuente_publica() in (None, "manual"):
        from dashboard.components.importacion import mostrar_importacion
        mostrar_importacion()

    if fuente_publica() == "jps":
        estado = database.estado_jps()
        st.subheader("Actualización de la JPS")
        st.caption(f"Fuente · {HISTORICAL_URL} · Intervalo de {intervalo_publico()} segundos")
        if estado.exito:
            st.write(f"Última lectura válida · {estado.exito:%d/%m/%Y %H:%M:%S} (Costa Rica)")
        if estado.error:
            st.warning(estado.error)
        if estado.error_historico:
            st.warning(f"Ampliación del historial pendiente · {estado.error_historico}")
        st.caption(f"Para estimar se requieren {MINIMO} registros consecutivos y una lectura vigente. "
                   "Se pausa el ranking si el último sorteo tiene más de 24 horas o la consulta falla.")

    try:
        df = database.cargar_sorteos()
    except Exception:
        st.error("No se pudieron cargar los datos.")
        st.stop()

    if df.empty:
        st.warning("No hay registros disponibles.")
        st.stop()

    # Validaciones de calidad
    total = len(df)

    duplicados_id = df["sorteo"].duplicated().sum()

    valores_nulos = df[
        ["sorteo", "fecha", "hora", "numero"]
    ].isna().sum().sum()

    numeros_invalidos = (
        ~df["numero"].astype("string").str.fullmatch(r"\d{2}")
    ).fillna(True).sum()

    # Dos sorteos registrados a la misma fecha y hora
    horarios_duplicados = (
        df.groupby(["fecha", "hora"], dropna=False)
        .filter(lambda grupo: len(grupo) > 1)
        .sort_values(["fecha", "hora", "sorteo"])
    )

    grupos_duplicados = (
        horarios_duplicados[["fecha", "hora"]]
        .drop_duplicates()
    )

    col1, col2, col3, col4 = st.columns(4)

    col1.metric("Registros", f"{total:,}")
    col2.metric("IDs duplicados", int(duplicados_id))
    col3.metric("Valores nulos", int(valores_nulos))
    col4.metric(
        "Horarios duplicados",
        len(grupos_duplicados),
    )

    st.divider()

    st.subheader("Estado de las validaciones")

    if duplicados_id == 0 and valores_nulos == 0 and numeros_invalidos == 0:
        st.success(
            "No se detectaron problemas de integridad "
            "en IDs, valores obligatorios ni formato de números."
        )
    else:
        st.warning(
            "Se detectaron problemas de integridad "
            "que requieren revisión."
        )

    st.write(f"**Números con formato inválido:** {numeros_invalidos}")

    st.divider()

    st.subheader("Anomalías de horarios")

    if horarios_duplicados.empty:
        st.success("No se detectaron horarios duplicados.")
    else:
        st.warning(
            f"Se encontraron {len(grupos_duplicados)} "
            "combinaciones de fecha y hora duplicadas."
        )

        st.dataframe(
            horarios_duplicados[
                ["sorteo", "fecha", "hora", "numero"]
            ],
            hide_index=True,
            width="stretch",
        )

        st.info(
            "Los horarios duplicados se presentan para revisión. "
            "No se modifican automáticamente los datos originales."
        )


if __name__ == "__main__":
    mostrar()
