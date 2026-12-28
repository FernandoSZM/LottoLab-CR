"""Programación publicada en la web JPS. Nunca se ejecuta el JavaScript recibido."""
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path

import requests

from src.runtime import exigir_local
from src.jps_client import acceso, JPSError
from src.data_validator import COSTA_RICA, normalize_api_draw
from src.prospective.engine import ErrorProspectivo

PAGINA = "https://jps.go.cr/resultados/nuevos-tiempos-reventados"
PORTADA = "https://jps.go.cr/"
ARCHIVO = Path(__file__).resolve().parents[2] / "data/audit/jps/web"
FUENTE_OFICIAL = re.compile(r"https://(?:[a-zA-Z0-9-]+\.)*jps\.go\.cr(?:/[^\s]*)?")
MAX_EDAD = timedelta(minutes=20)
VIGENCIA = timedelta(minutes=5)
MARGEN = timedelta(minutes=15)
CAMPOS_CACHE = ("Date", "Age", "Cache-Control", "ETag", "Last-Modified", "Expires", "Content-Type")


@dataclass(frozen=True)
class Constancia:
    objetivo: datetime
    anterior: int
    esperado: int
    estado: str
    verificada: datetime
    vence: datetime
    fuente: str
    huella: str
    respaldo: str
    especial: bool = False


@dataclass(frozen=True)
class Documento:
    url: str
    cuerpo: bytes
    recuperado: datetime
    cabeceras: dict

    @property
    def huella(self):
        return sha256(self.cuerpo).hexdigest()

    def caducidad(self):
        try:
            fecha = parsedate_to_datetime(self.cabeceras["Date"])
            edad = int(self.cabeceras.get("Age", "0"))
            if fecha.tzinfo is None or edad < 0 or edad >= MAX_EDAD.total_seconds():
                raise ValueError
            if fecha > self.recuperado + timedelta(seconds=30):
                raise ValueError
            origen = min(fecha, self.recuperado - timedelta(seconds=edad))
            limite = min(self.recuperado + VIGENCIA, origen + MAX_EDAD)
            if limite <= self.recuperado:
                raise ValueError
            return limite
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ErrorProspectivo("Fecha o antigüedad de caché JPS no verificable o vencida.") from None

    def archivar(self, carpeta):
        exigir_local()
        carpeta.mkdir(parents=True, exist_ok=True)
        marca = self.recuperado.strftime("%Y%m%dT%H%M%S.%fZ")
        nombre = f"{marca}_{self.huella}"
        with (carpeta / f"{nombre}.bin").open("xb") as archivo:
            archivo.write(self.cuerpo)
        with (carpeta / f"{nombre}.json").open("x", encoding="utf-8") as archivo:
            json.dump({"url": self.url, "recuperado": self.recuperado.isoformat(),
                       "sha256": self.huella, "cabeceras": self.cabeceras}, archivo, ensure_ascii=False)


def descargar(url, *, carpeta=ARCHIVO):
    if carpeta is not None:
        exigir_local()
    if url not in (PAGINA, PORTADA):
        raise ErrorProspectivo("Fuente de calendario desconocida.")
    try:
        with requests.Session() as sesion:
            r = acceso.get(sesion, url, headers={"Cache-Control": "no-cache", "Accept": "text/html"},
                           timeout=(5, 15), allow_redirects=False)
            if r.status_code != 200:
                raise ErrorProspectivo(f"JPS respondió HTTP {r.status_code}. Operación bloqueada.")
            doc = Documento(url, r.content, datetime.now(timezone.utc),
                            {k: r.headers[k] for k in CAMPOS_CACHE if k in r.headers})
    except JPSError as error:
        raise ErrorProspectivo(str(error)) from None
    except requests.RequestException:
        raise ErrorProspectivo("No se pudo verificar la conexión HTTPS con JPS.") from None
    if carpeta is not None:
        doc.archivar(carpeta)
    doc.caducidad()
    if not doc.cabeceras.get("Content-Type", "").lower().startswith("text/html"):
        raise ErrorProspectivo("Formato inesperado de la página JPS.")
    return doc


def _objetos(cuerpo):
    # Next.js fragmenta incluso un campo entre dos scripts. Reunir solo los segmentos de texto.
    try:
        html = cuerpo.decode("utf-8")
        partes = re.findall(r'self\.__next_f\.push\((\[1,".*?"\])\)</script>', html, re.S)
        texto = "".join(json.loads(p)[1] for p in partes)
        if not texto:
            raise ErrorProspectivo("Documento vacío o estructura de JPS desconocida.")
        for m in re.finditer(r'\{[^{}]*\}', texto):
            fragmento = m.group()
            if '"tipoLoteria"' in fragmento or '"tipoSorteoCode"' in fragmento:
                yield json.loads(fragmento)
    except ErrorProspectivo:
        raise
    except (UnicodeError, ValueError, IndexError):
        raise ErrorProspectivo("Estructura web de JPS ilegible. Revise el documento.") from None


def calendario(cuerpo):
    agenda = {}
    for item in _objetos(cuerpo):
        if item.get("tipoLoteria") != "Tiempos":
            continue
        try:
            numero = item["numeroSorteo"]
            fecha = item["fechaRealizacion"]
            hora = item["horaRealizacion"]
            if (type(numero) is not int or not 0 < numero < 2**63
                    or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T00:00:00", fecha)
                    or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", hora)):
                raise ValueError
            instante = datetime.fromisoformat(fecha[:10] + "T" + hora).replace(tzinfo=COSTA_RICA)
        except (KeyError, TypeError, ValueError):
            raise ErrorProspectivo("Cambió el formato de la programación de Nuevos Tiempos.") from None
        if agenda.setdefault(numero, instante) != instante:
            raise ErrorProspectivo("JPS publica horas incompatibles para un mismo sorteo.")
    if not agenda or any(agenda[a] >= agenda[b] for a, b in zip(sorted(agenda), sorted(agenda)[1:])):
        raise ErrorProspectivo("Calendario de Nuevos Tiempos ausente o cronología ambigua.")
    return agenda


def verificar(anterior, instante_anterior, ganador_anterior, documentos=None):
    docs = documentos if documentos is not None else [descargar(PAGINA), descargar(PORTADA)]
    if [d.url for d in docs] != [PAGINA, PORTADA]:
        raise ErrorProspectivo("Falta una de las dos publicaciones oficiales.")
    verificada = max(d.recuperado for d in docs)
    vence = min(d.caducidad() for d in docs)
    agendas = [calendario(d.cuerpo) for d in docs]
    esperado = anterior + 1
    objetivo = agendas[0].get(esperado)
    if not objetivo or any(a.get(anterior) != instante_anterior or a.get(esperado) != objetivo for a in agendas):
        raise ErrorProspectivo("Calendario inconsistente o sin predecesor y objetivo consecutivos verificables.")
    if not instante_anterior <= verificada < vence or objetivo <= verificada + MARGEN:
        raise ErrorProspectivo("Calendario vencido, resultado atrasado o margen de 15 minutos insuficiente.")
    for documento in docs:
        publicados, _ = resultados(documento)
        if max(publicados) != anterior or publicados[anterior] != (instante_anterior, ganador_anterior):
            raise ErrorProspectivo("JPS y el historial no coinciden en el último resultado. Sincronice y reintente.")
    # Diferencia descriptiva frente al día anterior, nunca una regla para inferir horarios.
    previas = {t.time() for t in agendas[0].values() if t.date() == objetivo.date() - timedelta(days=1)}
    especial = bool(previas and objetivo.time() not in previas)
    return Constancia(objetivo, anterior, esperado, "programado", verificada, vence,
                      PAGINA, docs[0].huella, docs[1].huella, especial)


def resultados(documento):
    """Segunda publicación para contrastar el histórico. Un estado numérico no acredita el resultado."""
    limite = documento.caducidad()
    publicados = {}
    for obj in _objetos(documento.cuerpo):
        if obj.get("tipoSorteoCode") != "nuevostiempos":
            continue
        try:
            dia = documento.recuperado.astimezone(COSTA_RICA).date()
            dato, _ = normalize_api_draw(obj, dia.min, dia)
        except ValueError:
            raise ErrorProspectivo("Resultado web de Nuevos Tiempos inválido.") from None
        jugado = datetime.combine(dato.draw_date, dato.draw_time, COSTA_RICA)
        valor = (jugado, dato.winning_number)
        if publicados.setdefault(dato.draw_id, valor) != valor:
            raise ErrorProspectivo("Resultados contradictorios en la publicación JPS.")
    if not publicados:
        raise ErrorProspectivo("No hay resultados web verificables para Nuevos Tiempos.")
    return publicados, limite
