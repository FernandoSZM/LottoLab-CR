from html import escape
from pathlib import Path

import streamlit as st

from dashboard.services import database
from src.prediction.frequencies import ESTRATEGIAS_RAPIDAS


def cabecera(fuente):
    st.html(Path(__file__).with_name("estilos.css"))
    st.html(f"""
    <header class="ll-brand">
      <div><svg viewBox="0 0 36 36" aria-hidden="true" width="36" height="36">
        <rect width="36" height="36" rx="10" fill="#075953"/>
        <path d="M10 24v-5m8 5V10m8 14V15" stroke="#a6efe0" stroke-width="4" stroke-linecap="round"/>
      </svg>LottoLab <span>CR</span></div>
      <small>{escape(fuente)}</small>
    </header>""")


def vacio(titulo, detalle):
    st.html(f'<section class="ll-empty"><strong>{escape(titulo)}</strong><p>{escape(detalle)}</p></section>')


def ranking(tabla):
    fichas = "".join(
        f'<div><small>#{i}</small><b>{int(n):02d}</b><span>{p:.2f} %</span></div>'
        for i, (n, p) in enumerate(tabla[["Número", "Probabilidad estimada (%)"]].values, 1)
    )
    st.html(f'<div class="ll-ranking" style="--columnas:{min(len(tabla), 5)}">{fichas}</div>')


def estrategia(fila):
    return ESTRATEGIAS_RAPIDAS.get(fila["strategy"], fila["strategy"])


def destacados(fila):
    return " · ".join(f"{numero:02d}" for numero in fila["top_5"])


def estado(fila):
    if fila["status"] == "evaluado":
        return "Evaluado · Acierto" if fila["hit_top_5"] else "Evaluado · Fallo"
    return {"sin_acreditacion": "Sin acreditación · excluido",
            "confirmado": "Confirmado · espera resultado",
            "pendiente": "Pendiente de confirmación"}.get(fila["status"], fila["status"].capitalize())


def predicciones_registradas():
    try:
        return database.prospectivo(completo=True)[1]
    except Exception:
        st.error("No se pudo consultar el registro prospectivo. Comprueba la conexión y los permisos.")
        st.stop()
