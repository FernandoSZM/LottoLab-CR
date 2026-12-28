import argparse
from datetime import date
from pathlib import Path
from time import perf_counter

from scripts.generar_comparacion import cargar_historial_local
from src.runtime import exigir_local
from src.prediction.backtest_metrics import resumir_backtesting
from src.prediction.backtest_storage import DIRECTORIO_BACKTESTING, guardar_backtesting
from src.prediction.backtesting import ConfiguracionBacktest, ESTRATEGIAS, RAPIDAS, simular_backtesting
from src.prediction.configuration import PERFILES_BACKTESTING


def main():
    exigir_local()
    parser = argparse.ArgumentParser(description="Ejecuta un backtesting retrospectivo con datos locales.")
    parser.add_argument("--csv", type=Path, help="Archivo histórico explícito. Por defecto se consulta PostgreSQL.")
    parser.add_argument("--auditoria-jps", type=Path, help="Directorio de JSON de JPS ya archivados.")
    parser.add_argument("--estrategias", nargs="+", choices=ESTRATEGIAS, default=RAPIDAS)
    parser.add_argument("--inicio", type=int, default=500)
    parser.add_argument("--reentrenar-cada", type=int, default=100)
    parser.add_argument("--perfil", choices=PERFILES_BACKTESTING, default="predictor")
    parser.add_argument("--desde", type=date.fromisoformat)
    parser.add_argument("--hasta", type=date.fromisoformat)
    parser.add_argument("--salida", type=Path, default=DIRECTORIO_BACKTESTING)
    args = parser.parse_args()
    try:
        if args.csv:
            datos = cargar_historial_local(args.csv, args.auditoria_jps)
        else:
            if args.auditoria_jps:
                parser.error("--auditoria-jps requiere --csv para un análisis de archivo.")
            from dashboard.services.database import cargar_sorteos
            datos = cargar_sorteos()
        config = ConfiguracionBacktest(
            tuple(args.estrategias), args.inicio, args.reentrenar_cada, args.desde, args.hasta, args.perfil,
        )
        resultado = simular_backtesting(datos, config)
        inicio = perf_counter()
        ruta = guardar_backtesting(resultado, args.salida)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")

    print(f"{resultado.metadatos['segundos_simulacion']:.3f} s de simulación · "
          f"{perf_counter() - inicio:.3f} s de guardado · {len(resultado.exclusiones)} exclusiones")
    print(f"Ajustes por modelo costoso · {resultado.metadatos['ajustes_por_modelo']}")
    if resultado.historial.empty:
        print(f"El período carece de objetivos evaluables. Diagnóstico guardado en {ruta}")
        return 2
    resumen = resumir_backtesting(resultado.historial)
    columnas = [
        "estrategia", "predicciones", "tasa_top_5", "esperado_top_5",
        "delta_tasa_top_5", "delta_esperado_vs_teorico_top_5", "log_loss", "brier",
    ]
    print(resumen[columnas].to_string(index=False))
    print(f"Ejecución guardada en {ruta}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
