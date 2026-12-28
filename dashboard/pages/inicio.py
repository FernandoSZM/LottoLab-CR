from html import escape

import streamlit as st

from dashboard.components.ui import ranking, vacio
from dashboard.services.database import cargar_sorteos, estado_jps, lector_local, prospectivo, tabla_jps
from src.runtime import fuente_publica, jps_autorizada
from dashboard.components.predictor import estimar, revision
from src.public_results import MINIMO
from dashboard.services import manual


oficial = fuente_publica() == "jps"
local = fuente_publica() is None
historico = not (oficial or local)
prueba = None
cabecera = st.container()
accion = "Generar estimación histórica" if historico else "Generar predicción"
generar = st.button(accion, type="primary", icon=":material/analytics:")
if generar:
    st.session_state.pop("ranking_inicio", None)
try:
    datos = None if oficial else cargar_sorteos()
    estado = None
    if oficial or (local and jps_autorizada()):
        lector = lector_local(datos) if local else None
        if generar and jps_autorizada():
            with st.spinner("Comprobando el último resultado con la JPS…"):
                estado = lector.obtener(completar=True) if local else estado_jps(comprobar=True)
        else:
            estado = lector.consultar_cache() if local else estado_jps()
        if not local:
            datos = tabla_jps(estado)
    elif manual.habilitado():
        prueba = manual.constancia(datos)
except Exception:
    st.session_state.pop("ranking_inicio", None)
    st.error("No se pudo validar el historial. Revisa la continuidad de los sorteos en Laboratorio.")
    st.stop()

if prueba:
    cabecera.caption(f"Verificación manual · {prueba['comprobacion'][:19].replace('T', ' ')} · "
                     f"Vence a las {prueba['vence'][11:19]} (Costa Rica)")
if oficial and not datos.empty:
    etiqueta = "Último resultado oficial disponible"
else:
    etiqueta = "Último resultado disponible"

if estado and estado.comprobacion:
    situacion = "Sin actualización verificada" if not estado.estimable else "Verificación automática"
    cabecera.caption(f"{situacion} · Última comprobación {estado.comprobacion:%d/%m/%Y %H:%M} (Costa Rica)")
if oficial and datos.empty:
    detalle = "Pulsa Generar predicción para consultar los resultados."
    if not jps_autorizada():
        detalle = "La consulta a la JPS no está habilitada. No podemos verificar el último resultado."
    elif estado.comprobacion:
        detalle = "No pudimos comprobar los resultados. Inténtalo de nuevo más tarde."
    vacio("Sin resultado oficial disponible", detalle)
    st.stop()

if datos.empty:
    st.session_state.pop("ranking_inicio", None)
    vacio("Sin resultados disponibles", "El ranking aparecerá al disponer de un historial de sorteos.")
    st.stop()

ultimo = datos.iloc[-1]
cabecera.html(f"""
<section class="ll-banner">
  <div><small>COSTA RICA</small><h1>Nuevos Tiempos</h1>
  <p>{"Fecha del sorteo" if oficial else "Corte de datos"} · {ultimo.fecha:%d/%m/%Y} a las {escape(str(ultimo.hora)[:5])}</p></div>
  <div class="ll-result"><b>{int(ultimo.numero):02d}</b>
  <div><small>{etiqueta}</small><p>Sorteo #{int(ultimo.sorteo)}</p></div></div>
</section>""")

try:
    agenda = prospectivo(solo_agenda=True)[0]
except Exception:
    agenda = None
    st.caption("No se pudo comprobar la programación de sorteos.")
if agenda and agenda.get("current_slot") and agenda["expected_draw_id"] == int(ultimo.sorteo) + 1:
    st.success(f"Próximo sorteo verificado · #{agenda['expected_draw_id']} · "
               f"{agenda['target_local']:%d/%m/%Y a las %H:%M} (Costa Rica)")

permitido = historico or bool(prueba) or bool(estado and estado.estimable)
if historico and not prueba:
    st.caption("Solo estimación histórica. No corresponde al próximo sorteo real.")
elif estado and not estado.desactualizado and len(datos) < MINIMO:
    st.caption(f"Aún no hay suficiente historial oficial continuo para mostrar estimaciones. "
               f"Hay {len(datos)} de {MINIMO} sorteos necesarios.")
elif not permitido and (generar or (estado and estado.comprobacion)):
    st.info("No se pudo verificar el último resultado. Predicción bloqueada. "
            "Puedes consultar el corte histórico en Laboratorio → Predictor experimental.")


def mostrar_ranking():
    st.subheader("Ranking experimental")
    if prueba:
        st.caption("Corte acreditado manualmente. No se consultó la JPS de forma automática.")
    st.write("Estimación experimental basada en los números que siguieron al último resultado. "
             "No se registra como predicción prospectiva.")
    cantidad = st.segmented_control("Números destacados", [3, 5, 10], default=5,
                                    format_func=lambda k: f"Top {k}", label_visibility="collapsed",
                                    required=True)
    clave = revision(datos), estado.comprobacion if estado else prueba
    if not permitido:
        st.session_state.pop("ranking_inicio", None)
        return
    if generar:
        try:
            with st.spinner("Preparando la estimación…"):
                resultado = estimar(datos, None, None, "Markov")
                if (prueba and manual.constancia(datos) != prueba) or (estado and not estado.estimable):
                    raise ValueError
        except ValueError:
            st.info("Hace falta un último resultado inequívoco para calcular el ranking.")
            return
        st.session_state.ranking_inicio = clave, resultado
    guardado = st.session_state.get("ranking_inicio")
    if guardado and guardado[0] != clave:
        st.session_state.pop("ranking_inicio", None)
    if guardado and guardado[0] == clave:
        st.caption(f"Último sorteo utilizado · #{int(ultimo.sorteo)} · {ultimo.fecha:%d/%m/%Y} "
                   f"{ultimo.hora} (Costa Rica)")
        resultado = guardado[1]
        muestra = resultado["transiciones_origen"]
        if muestra:
            ranking(resultado["ranking"].head(cantidad))
            st.caption(f"Hay {muestra} antecedentes con un resultado consecutivo tras el {int(ultimo.numero):02d}. "
                       "Los porcentajes son estimaciones. Los empates se ordenan de menor a mayor.")
        else:
            st.info("Sin antecedentes consecutivos para este número. Los 100 números tienen el mismo peso.")


if permitido or local:
    mostrar_ranking()
else:
    st.session_state.pop("ranking_inicio", None)

st.divider()
a, b, c = st.columns(3)
a.metric("Sorteos en el historial", f"{len(datos):,}")
b.metric("Números distintos", datos["numero"].nunique())
c.metric("Primer registro", f"{datos.iloc[0].fecha:%d/%m/%Y}")
if oficial:
    st.caption("Fuente · [Junta de Protección Social](https://jps.go.cr/resultados/nuevos-tiempos-reventados) "
               "· Hora de Costa Rica. Los resultados anteriores no garantizan aciertos.")
else:
    st.caption("Los resultados anteriores no garantizan aciertos. Consulta Rendimiento para comparar con el azar.")
