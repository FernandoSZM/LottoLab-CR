import argparse
import json
import os
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import UUID

import psycopg

from src import db_loader
from src.runtime import exigir_local
from src.prospective import service
from src.prospective.engine import EXPERIMENTO, ErrorProspectivo


@contextmanager
def conexion_operativa(rol, servicio=None):
    """Falla antes de escribir si libpq apunta al dueño o mezcla responsabilidades."""
    with db_loader.connect_db(service=servicio) as conn:
        valida = conn.execute("""
            SELECT NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolbypassrls)
                AND NOT pg_has_role(d.datdba,'USAGE')
                AND NOT has_schema_privilege('public','CREATE')
                AND NOT pg_has_role('lottolab_owner','MEMBER')
                AND NOT pg_has_role((SELECT relowner FROM pg_class WHERE oid='public.draws'::regclass), 'MEMBER')
                AND pg_has_role(%s::name,'USAGE')
                AND (SELECT count(*) FROM pg_roles g WHERE g.rolname IN
                     ('lottolab_calendar','lottolab_sync','lottolab_generator','lottolab_verifier',
                      'lottolab_evaluator','lottolab_dashboard') AND pg_has_role(g.oid,'MEMBER'))=1
            FROM pg_roles r,pg_database d WHERE r.rolname=current_user AND d.datname=current_database()
        """, ("lottolab_" + rol,)).fetchone()[0]
        conn.rollback()
        if not valida:
            raise ErrorProspectivo(f"Se necesita una cuenta exclusiva de mínimo privilegio para {rol}.")
        yield conn


def main(argv=None):
    parser = argparse.ArgumentParser(description="Registro prospectivo de Nuevos Tiempos.")
    comandos = parser.add_subparsers(dest="comando", required=True)
    comandos.add_parser("proximo", help="Inspecciona el próximo objetivo con constancia oficial vigente.")
    calendario = comandos.add_parser("registrar-calendario", help="Verifica las dos páginas oficiales de JPS.")
    confirmar = comandos.add_parser("confirmar", help="Recupera un lote existente después de una desconexión.")
    confirmar.add_argument("--lote", type=UUID, required=True)
    revisar = comandos.add_parser("revisar", help="Añade una decisión supervisada respaldada por evidencia oficial.")
    revisar.add_argument("--lote", type=UUID, required=True)
    revisar.add_argument("--revision", type=int, required=True, help="Último evaluation_id o 0 si no hay eventos.")
    revisar.add_argument("--estado", choices=["cancelado", "evaluado", "discrepancia"], required=True)
    revisar.add_argument("--fuente", required=True)
    revisar.add_argument("--evidencia", type=Path, required=True)
    revisar.add_argument("--motivo", required=True)
    revisar.add_argument("--ganador")
    revisar.add_argument("--celebrado", type=datetime.fromisoformat)
    generar = comandos.add_parser("generar", help="Calcula los ocho pronósticos sobre el mismo corte.")
    evaluar = comandos.add_parser("evaluar", help="Consulta los resultados oficiales ya sincronizados.")
    historial = comandos.add_parser("historial", help="Muestra predicciones reales registradas.")
    rendimiento = comandos.add_parser("rendimiento", help="Informa tasas, tamaños de muestra y referencias.")
    for comando in (calendario, generar, evaluar, confirmar, revisar):
        modo = comando.add_mutually_exclusive_group()
        modo.add_argument("--apply", action="store_true", help="Autoriza escribir en PostgreSQL.")
        modo.add_argument("--dry-run", action="store_true", help="Solo lectura (predeterminado).")
    for comando in (evaluar, historial, rendimiento):
        comando.add_argument("--experimento", default=EXPERIMENTO)
    historial.add_argument("--limite", type=int, default=80)

    args = parser.parse_args(argv)
    try:
        exigir_local()
    except (PermissionError, ValueError) as error:
        parser.error(str(error))
    try:
        if getattr(args, "apply", False) and not os.getenv("LOTTO_DB_SERVICE"):
            raise ErrorProspectivo("Seleccione un servicio libpq de mínimo privilegio con LOTTO_DB_SERVICE.")
        if args.comando == "generar" and args.apply:
            verificador = os.getenv("LOTTO_VERIFIER_SERVICE")
            if not verificador or verificador == os.environ["LOTTO_DB_SERVICE"]:
                raise ErrorProspectivo("Se requiere LOTTO_VERIFIER_SERVICE independiente.")
            with conexion_operativa("verifier", verificador) as previa:
                previa.execute("SELECT batch_id FROM public.prospective_confirmations LIMIT 0")
            salida = service.generar_confirmado(
                lambda: conexion_operativa("generator"), lambda: conexion_operativa("verifier", verificador)
            )
        else:
            salida = ejecutar(args)
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedFunction):
        parser.exit(2, "Falta la migración prospectiva o los metadatos de sincronización. Consulta el README.\n")
    except psycopg.errors.InsufficientPrivilege:
        parser.exit(2, "El servicio no tiene permisos para esta operación. Revise los roles del piloto.\n")
    except psycopg.errors.CheckViolation as error:
        parser.exit(2, f"{error.diag.message_primary}\n")
    except (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled, psycopg.errors.DeadlockDetected):
        parser.exit(2, "PostgreSQL está ocupado. Reintenta mientras la constancia y el horario sigan vigentes.\n")
    except (ErrorProspectivo, db_loader.DatabaseConfigError) as error:
        parser.exit(2, f"{error}\n")
    except PermissionError:
        parser.exit(2, "Operación no autorizada. Comprueba los permisos de acceso.\n")
    except OSError:
        parser.exit(2, "No se pudieron leer los archivos locales de la constancia o del código.\n")
    except psycopg.Error:
        parser.exit(2, "No se pudo completar la operación en PostgreSQL.\n")

    print(json.dumps(salida, ensure_ascii=False, indent=2, default=str))
    return 0


def ejecutar(args):
    exigir_local()
    roles = {"registrar-calendario": "calendar", "confirmar": "verifier",
             "evaluar": "evaluator", "revisar": "evaluator"}
    conexion = conexion_operativa(roles[args.comando]) if getattr(args, "apply", False) else db_loader.connect_db()
    with conexion as conn:
        if args.comando == "proximo":
            return service.inspeccionar_objetivo(conn)
        if args.comando == "registrar-calendario":
            constancia = service.consultar_calendario(conn)
            return dict(service.registrar_constancia(conn, constancia, aplicar=args.apply),
                        calendario=asdict(constancia))
        if args.comando == "generar":
            return service.generar(conn, aplicar=False)
        if args.comando == "confirmar":
            return service.confirmar(conn, args.lote, aplicar=args.apply)
        if args.comando == "revisar":
            return service.revisar(conn, lote_id=args.lote, revision=args.revision, estado=args.estado,
                                   motivo=args.motivo, fuente=args.fuente, evidencia=args.evidencia,
                                   ganador=args.ganador, jugado=args.celebrado, aplicar=args.apply)
        if args.comando == "evaluar":
            decisiones = service.evaluar_pendientes(conn, aplicar=args.apply, experimento=args.experimento)
            return {"modo": "apply" if args.apply else "dry-run",
                    "lotes": Counter(fila["estado"] for fila in decisiones), "decisiones": decisiones}
        if args.comando == "historial":
            return service.historial(conn, experimento=args.experimento, limite=args.limite)
        return service.rendimiento(conn, experimento=args.experimento)


if __name__ == "__main__":
    raise SystemExit(main())
