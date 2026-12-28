import argparse
import json
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path

import pandas as pd
from threadpoolctl import threadpool_limits

from src.runtime import exigir_local
from src.data_validator import api_draw_slots, normalize_api_draw
from src.prediction.comparison import comparar_periodos, seleccionar_suavizado_markov
from src.prediction.dataset import dividir_periodos_comparacion
from src.prediction.markov import COLUMNAS_SORTEO, preparar_secuencia


RAIZ_PROYECTO = Path(__file__).resolve().parents[1]
ARCHIVO_RESULTADOS = RAIZ_PROYECTO / "results" / "comparacion_markov.csv"


def cargar_historial_local(csv, auditoria=None):
    datos = pd.read_csv(csv, usecols=COLUMNAS_SORTEO, dtype={"numero": "string"})
    if auditoria is None:
        return datos

    secuencia = preparar_secuencia(datos)
    if not secuencia.filas_validas.all() or secuencia.ids_repetidos.any():
        raise ValueError("El CSV base debe contener resultados válidos con IDs únicos.")
    sorteos = {fila[0]: fila for fila in secuencia.datos.itertuples(index=False, name=None)}
    archivos = sorted(auditoria.glob("*.json"))
    if not archivos:
        raise ValueError("El directorio de auditoría no contiene archivos JSON.")

    verificados = set()
    for archivo in archivos:
        _, fecha_inicio, fecha_fin, esperado = archivo.stem.split("_")
        cuerpo = archivo.read_bytes()
        if sha256(cuerpo).hexdigest() != esperado:
            raise ValueError(f"El SHA-256 no coincide para {archivo.name}.")
        bloque = (fecha_inicio, fecha_fin, esperado)
        if bloque in verificados:
            continue
        verificados.add(bloque)
        dias = json.loads(cuerpo)
        if not isinstance(dias, list) or any(not isinstance(dia, dict) or "dia" not in dia for dia in dias):
            raise ValueError(f"El JSON de auditoría tiene una estructura inválida en {archivo.name}.")
        inicio, fin = date.fromisoformat(fecha_inicio), date.fromisoformat(fecha_fin)
        for raw in api_draw_slots(dias):
            sorteo, _ = normalize_api_draw(raw, inicio, fin)
            registro = (
                sorteo.draw_id, pd.Timestamp(sorteo.draw_date), str(sorteo.draw_time), sorteo.winning_number,
            )
            if sorteos.setdefault(sorteo.draw_id, registro) != registro:
                raise ValueError(f"El sorteo {sorteo.draw_id} difiere entre las fuentes locales.")
    return pd.DataFrame(sorteos.values(), columns=COLUMNAS_SORTEO)


def generar_comparacion(datos=None, *, salida=ARCHIVO_RESULTADOS):
    exigir_local()
    if salida.exists():
        raise FileExistsError(f"El informe ya existe en {salida}. Elige una ruta libre con --output.")
    if datos is None:
        from dashboard.services.database import cargar_sorteos

        datos = cargar_sorteos()

    train, validacion, reservada, posterior = dividir_periodos_comparacion(datos)
    parametros, cuadricula = seleccionar_suavizado_markov(train, validacion)
    pruebas = {"Prueba histórica reservada": reservada}
    if not posterior.empty:
        pruebas["Período adicional"] = posterior

    # Limita la sobrecarga de BLAS/OpenMP con los clasificadores multiclase.
    with threadpool_limits(limits=2):
        desarrollo = comparar_periodos(
            train, {"Validación de desarrollo": validacion}, suavizado=parametros,
        )
        fuera_muestra = comparar_periodos(
            pd.concat([train, validacion], ignore_index=True), pruebas, suavizado=parametros,
        )
    resultados = pd.concat([desarrollo, fuera_muestra], ignore_index=True)
    orden = ["Validación de desarrollo", *pruebas]
    resultados["periodo"] = pd.Categorical(resultados["periodo"], categories=orden, ordered=True)
    resultados = resultados.sort_values(["periodo", "log_loss"], ignore_index=True)
    resultados["intensidad_markov"], resultados["previa_markov"] = parametros
    resultados["fecha_generacion_utc"] = datetime.now(timezone.utc).isoformat()

    salida.parent.mkdir(parents=True, exist_ok=True)
    with salida.open("x", encoding="utf-8", newline="") as archivo:
        resultados.to_csv(archivo, index=False)

    print("Selección de suavizado en validación cronológica\n" + cuadricula.to_string(index=False))
    columnas = ["periodo", "modelo", "sorteos", "sorteos_excluidos", "log_loss", "top_3", "top_5", "top_10"]
    print("\n" + resultados[columnas].to_string(index=False))
    print(f"\nInforme guardado en {salida}")
    return resultados


def main():
    parser = argparse.ArgumentParser(description="Compara los modelos de LottoLab CR por período.")
    parser.add_argument("--csv", type=Path, help="Historial local. Si se omite, lee PostgreSQL.")
    parser.add_argument("--auditoria-jps", type=Path, help="Directorio local de auditoría para ampliar el CSV.")
    parser.add_argument("--output", type=Path, default=ARCHIVO_RESULTADOS, help="Ruta nueva para el informe.")
    args = parser.parse_args()
    if args.auditoria_jps is not None and args.csv is None:
        parser.error("--auditoria-jps requiere --csv.")
    try:
        datos = cargar_historial_local(args.csv, args.auditoria_jps) if args.csv is not None else None
        generar_comparacion(datos, salida=args.output)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
