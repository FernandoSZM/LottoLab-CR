import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pandas as pd

from src.runtime import exigir_local
from src.analysis.randomness import ResultadoAzar


DIRECTORIO_AZAR = Path(__file__).resolve().parents[2] / "results" / "azar"
TABLAS = ("pruebas", "ventanas", "transiciones", "calendario", "espectro")


def resumir_azar(resultado):
    datos, pruebas = resultado.metadatos, resultado.pruebas
    config = datos["configuracion"]
    alpha = config["alpha"]
    inferencia = pruebas.dropna(subset=["p"]).sort_values(["p_ajustado", "p"])
    significativas = inferencia.loc[inferencia["p_ajustado"].le(alpha)]
    lineas = [
        "# Laboratorio de azar", "",
        f"Historial del {datos['primer_instante']} al {datos['ultimo_instante']}. "
        f"{datos['validos']:,} sorteos de {datos['filas']:,} · tramos {datos['longitudes_tramos']} · "
        f"{datos['segundos_analisis']:.2f} s de análisis.", "",
        f"Semilla {config['semilla']} · {config['permutaciones']:,} réplicas Monte Carlo por contraste "
        f"cuando corresponde · Holm dentro de cada familia con α={alpha:g}.", "",
        f"Contrastes evaluables: {len(inferencia):,}. Con p ajustado ≤ α: {len(significativas):,}. "
        "La tabla incluye el menor p de cada familia y todos los contrastes que pasan Holm.", "",
        "| Técnica | Hipótesis nula | Contraste | n | Efecto | p | p Holm | Estabilidad | Clasificación |",
        "|---|---|---|---:|---|---:|---:|---|---|",
    ]
    destacados = pd.concat([inferencia.groupby("familia", sort=False).head(1), significativas])
    destacados = destacados.drop_duplicates(["familia", "variable", "contraste"])
    for fila in destacados.itertuples():
        lineas.append(
            f"| {fila.tecnica} | {fila.hipotesis} | {fila.variable}, {fila.contraste} | {fila.n:,} | "
            f"{fila.efecto:.5g} {fila.unidad} | {fila.p:.5g} | {fila.p_ajustado:.5g} | "
            f"{fila.estabilidad} | {fila.clasificacion} |"
        )
    lineas.extend(["", "## Alcance predictivo", ""])
    candidatos = significativas[significativas["clasificacion"] == "Candidato para validación predictiva"]
    if candidatos.empty:
        lineas.append("Los criterios de esta ejecución no identificaron una hipótesis para pasar a backtesting.")
    else:
        for fila in candidatos.itertuples():
            lineas.append(f"- Validar {fila.tecnica.lower()} de {fila.variable} en el retardo {fila.retardo:g} "
                          "con una estrategia preespecificada y un período futuro.")
    lineas.extend([
        "",
        "Las mitades temporales son comprobaciones descriptivas sobre datos ya explorados. Las bandas de ACF "
        "y las pruebas de Ljung–Box y rachas son aproximadas. Los p de Monte Carlo tienen resolución "
        "1/(réplicas+1). Las permutaciones suponen intercambiabilidad bajo la hipótesis correspondiente. "
        "El espectro se inspecciona de forma descriptiva. Una señal exige validación prospectiva.",
        "",
    ])
    return "\n".join(lineas)


def guardar_azar(resultado, directorio=DIRECTORIO_AZAR):
    exigir_local()
    directorio = Path(directorio)
    directorio.mkdir(parents=True, exist_ok=True)
    destino = directorio / uuid4().hex
    with TemporaryDirectory(dir=directorio) as temporal:
        carpeta = Path(temporal) / "ejecucion"
        carpeta.mkdir()
        for tabla in TABLAS:
            getattr(resultado, tabla).to_csv(carpeta / f"{tabla}.csv", index=False)
        (carpeta / "metadatos.json").write_text(
            json.dumps(resultado.metadatos, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        (carpeta / "informe.md").write_text(resumir_azar(resultado), encoding="utf-8")
        carpeta.rename(destino)
    return destino


def cargar_azar(carpeta):
    carpeta = Path(carpeta)
    metadatos = json.loads((carpeta / "metadatos.json").read_text(encoding="utf-8"))
    if metadatos["version"] != 1:
        raise ValueError("Versión de resultados de azar no compatible.")
    tablas = {tabla: pd.read_csv(carpeta / f"{tabla}.csv", dtype={"contraste": str}) for tabla in TABLAS}
    return ResultadoAzar(metadatos, **tablas)
