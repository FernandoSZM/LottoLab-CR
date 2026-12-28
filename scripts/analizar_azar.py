import argparse
from pathlib import Path
from time import perf_counter

from scripts.generar_comparacion import cargar_historial_local
from src.runtime import exigir_local
from src.analysis.randomness import ConfiguracionAzar, analizar_azar
from src.analysis.randomness_storage import DIRECTORIO_AZAR, guardar_azar, resumir_azar


def main():
    exigir_local()
    parser = argparse.ArgumentParser(description="Investiga patrones retrospectivos con archivos locales.")
    parser.add_argument("--csv", type=Path, help="Archivo histórico explícito. Por defecto se consulta PostgreSQL.")
    parser.add_argument("--auditoria-jps", type=Path, help="JSON locales previamente archivados.")
    parser.add_argument("--permutaciones", type=int, default=1999)
    parser.add_argument("--semilla", type=int, default=20261202)
    parser.add_argument("--max-retardo", type=int, default=60)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--salida", type=Path, default=DIRECTORIO_AZAR)
    args = parser.parse_args()
    try:
        inicio = perf_counter()
        if args.csv:
            datos = cargar_historial_local(args.csv, args.auditoria_jps)
        else:
            if args.auditoria_jps:
                parser.error("--auditoria-jps requiere --csv para un análisis de archivo.")
            from dashboard.services.database import cargar_sorteos
            datos = cargar_sorteos()
        carga = perf_counter() - inicio
        config = ConfiguracionAzar(args.permutaciones, args.semilla, args.max_retardo, args.alpha)
        resultado = analizar_azar(datos, config)
        resultado.metadatos["segundos_carga_local"] = carga
        inicio_guardado = perf_counter()
        ruta = guardar_azar(resultado, args.salida)
        guardado = perf_counter() - inicio_guardado
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    print(resumir_azar(resultado))
    print(f"Carga {carga:.2f} s · guardado {guardado:.2f} s")
    print(f"Resultados guardados en {ruta}")


if __name__ == "__main__":
    main()
