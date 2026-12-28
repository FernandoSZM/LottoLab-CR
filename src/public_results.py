"""Lectura incremental de Nuevos Tiempos. Sin PostgreSQL, archivos de auditoría ni escrituras."""
from dataclasses import dataclass, replace
from time import monotonic
from datetime import date, datetime, timedelta
from itertools import pairwise
from threading import Lock

import requests

from src.data_validator import COSTA_RICA, Draw, api_draw_slots, missing_id_ranges
from src.jps_client import JPSClient, JPSError
from src.jps_download import Download
from src.prediction.frequencies import VENTANAS
from src.runtime import jps_autorizada
from src.prospective import calendar
from src.prospective.engine import ErrorProspectivo

MINIMO = max(VENTANAS.values())
BLOQUE = timedelta(days=29)  # 30 días inclusivos, igual que el sincronizador.
ANTIGUEDAD = timedelta(hours=24)


def instante(sorteo):
    return datetime.combine(sorteo.draw_date, sorteo.draw_time, COSTA_RICA)


@dataclass(frozen=True)
class Estado:
    sorteos: tuple[Draw, ...] = ()
    comprobacion: datetime | None = None
    exito: datetime | None = None
    error: str = ""
    error_historico: str = ""
    vence: datetime | None = None
    metodo: str = ""

    @property
    def desactualizado(self):
        return (bool(self.error) or not self.comprobacion or not self.sorteos
                or self.comprobacion - instante(self.sorteos[-1]) > ANTIGUEDAD)

    @property
    def estimable(self):
        return (not self.desactualizado and len(self.sorteos) >= MINIMO and self.vence is not None
                and datetime.now(COSTA_RICA) < self.vence)


class LoteInvalido(ValueError):
    pass


def consultar(cliente, inicio, fin, ahora):
    lote = Download()
    for dia in cliente.historical(inicio, fin):
        try:
            fecha = date.fromisoformat(dia["dia"].split("T")[0])
        except (AttributeError, ValueError):
            raise LoteInvalido("Fecha de publicación inválida.") from None
        if not inicio <= fecha <= fin:
            raise LoteInvalido("Día fuera del intervalo solicitado.")
        for raw in api_draw_slots([dia]):
            lote.add(raw, fecha, fecha)
    if lote.invalid or lote.invalid_metadata or lote.conflicts:
        raise LoteInvalido("Registros inválidos o duplicados contradictorios.")
    if not lote.draws:
        raise LoteInvalido("Respuesta sin resultados.")
    if missing_id_ranges(lote.draws):
        raise LoteInvalido("Faltan identificadores en la respuesta.")
    # Conservar solo las cuatro columnas necesarias, sin textos ni metadatos de la API.
    filas = tuple(Draw(d.draw_id, d.draw_date, d.draw_time, d.winning_number)
                  for _, d in sorted(lote.draws.items()))
    if instante(filas[-1]) > ahora or any(instante(a) >= instante(b) for a, b in pairwise(filas)):
        raise LoteInvalido("Hora futura o cronología ambigua.")
    return filas


def actualizar(cliente, anteriores, ahora):
    hoy = ahora.date()
    inicio = anteriores[-1].draw_date if anteriores else hoy - BLOQUE
    fin = min(hoy, inicio + BLOQUE)
    nuevas = consultar(cliente, inicio, fin, ahora)
    if not anteriores:
        return nuevas
    # Releer el último día completo para detectar correcciones y turnos pendientes.
    solape = tuple(d for d in anteriores if d.draw_date == inicio)
    if nuevas[:len(solape)] != solape:
        raise LoteInvalido("El corte previo y la respuesta no coinciden.")
    return anteriores + nuevas[len(solape):]


def ampliar(cliente, actuales, ahora):
    fin = actuales[0].draw_date - timedelta(days=1)
    previos = consultar(cliente, fin - BLOQUE, fin, ahora)
    if previos[-1].draw_id + 1 != actuales[0].draw_id:
        raise LoteInvalido("El bloque anterior no es consecutivo.")
    return previos + actuales


def confirmar_publicaciones(filas):
    ultimo = filas[-1]
    documentos = [calendar.descargar(url, carpeta=None) for url in (calendar.PAGINA, calendar.PORTADA)]
    prueba = calendar.verificar(ultimo.draw_id, instante(ultimo), ultimo.winning_number, documentos)
    vence = min(prueba.vence, prueba.objetivo - calendar.MARGEN)
    if datetime.now(COSTA_RICA) >= vence:
        raise LoteInvalido("La verificación venció antes de completar la consulta.")
    return vence


class ResultadosPublicos:
    """Comparte el historial. Solo solicitudes simultáneas pueden compartir una verificación."""

    def __init__(self, intervalo, inicial=()):
        self.intervalo = timedelta(seconds=intervalo)
        self.estado = Estado(inicial)
        self.local = bool(inicial)
        self._terminada = 0
        self._reintentar_historia = 0
        self._lock = Lock()

    def consultar_cache(self):
        previo = self.estado
        if previo.comprobacion and datetime.now(COSTA_RICA) - previo.comprobacion >= self.intervalo:
            return replace(previo, error="La comprobación ha caducado.")
        return previo

    def obtener(self, ahora=None, *, completar=False):
        if not jps_autorizada():
            raise PermissionError("Consulta pública no habilitada.")
        solicitado = monotonic()
        with self._lock:
            ahora = (ahora or datetime.now(COSTA_RICA)).astimezone(COSTA_RICA)
            previo = self.estado
            if solicitado <= self._terminada or (
                not completar and previo.comprobacion and ahora - previo.comprobacion < self.intervalo
            ):
                return previo
            with requests.Session() as sesion:
                cliente = JPSClient(sesion, timeout=(3, 6), attempts=2)
                limite = monotonic() + 25
                try:
                    filas = actualizar(cliente, previo.sorteos, ahora)
                    if self.local and filas != previo.sorteos:
                        raise LoteInvalido("PostgreSQL requiere sincronización antes de estimar.")
                    while (not self.local and completar and filas[-1].draw_date + BLOQUE < ahora.date()
                           and monotonic() < limite):
                        siguientes = actualizar(cliente, filas, ahora)
                        if siguientes == filas:
                            break
                        filas = siguientes
                except (JPSError, LoteInvalido) as error:
                    self.estado = Estado(previo.sorteos, ahora, previo.exito, error=str(error))
                    self._terminada = monotonic()
                    return self.estado
                # El relleno histórico es independiente. Su fallo nunca descarta un resultado reciente.
                aplazado = monotonic() < self._reintentar_historia
                incidencia = previo.error_historico if aplazado else ""
                for _ in range(12 if completar else int(bool(previo.sorteos))):
                    if aplazado or self.local or len(filas) >= MINIMO or ahora - instante(filas[-1]) > ANTIGUEDAD or monotonic() >= limite:
                        break
                    try:
                        filas = ampliar(cliente, filas, ahora)
                    except (JPSError, LoteInvalido) as error:
                        self._reintentar_historia = monotonic() + self.intervalo.total_seconds()
                        incidencia = str(error)
                        break
                estado = Estado(filas, ahora, ahora, error_historico=incidencia)
                if len(filas) >= MINIMO and not estado.desactualizado:
                    try:
                        vence = confirmar_publicaciones(filas)
                        estado = replace(estado, vence=min(vence, datetime.now(COSTA_RICA) + self.intervalo), metodo="Automática")
                    except (LoteInvalido, ErrorProspectivo, JPSError) as error:
                        estado = replace(estado, error=str(error))
                self.estado = estado
                self._terminada = monotonic()
                return self.estado
