# Piloto supervisado de Nuevos Tiempos

El experimento `nuevos-tiempos-rapidas-v1` usa las ocho estrategias rápidas del perfil
`predictor`. Solo se generan lotes para el siguiente ID oficial tras una serie continua
desde 16907 y 1.000 sorteos finales inequívocos. Las fechas ambiguas anteriores se
conservan en la huella, fuera de los conteos. Se desempata por número ascendente.
Un cambio de protocolo exige un experimento nuevo.

Las herramientas de operación requieren `export LOTTO_MODE=local` en cada
terminal del piloto. El modo se selecciona en el proceso antes de leer credenciales.
Mantener estas terminales separadas del servicio de demostración.

Los accesos JPS están cerrados por defecto, también en modo local. Consultar
[autorización y límites](publicacion.md#consultas-bajo-demanda) antes de operar.
No cambiar la versión con lotes pendientes de confirmación. El manifiesto
incluye el cliente HTTP y las dependencias actualizadas.

## Antes de habilitar escrituras

1. Conservar una copia identificable del código, dependencias, migración y respaldo. Ensayar
   la restauración en una base aislada. Verificar PostgreSQL 17+ con `public.draws` y
   los metadatos de 06, relojes sincronizados en cliente y servidor, zona de Costa Rica
   para el calendario y espacio suficiente para las evidencias. Evitar cambios de código
   mientras haya lotes por confirmar.
2. Desde la raíz, ejecutar la suite como usuario sin privilegios administrativos. Las
   pruebas de instalación crean roles únicamente en un clúster temporal con socket privado.

```bash
source .venv/bin/activate
LOTTO_TEST_LOCAL_POSTGRES=1 python -m pytest -q
sha256sum sql/07*.sql
```

3. Preparar un servicio libpq de mantenimiento llamado `ll_admin` con acceso al destino
   comprobado. Revisar el destino antes de cada instalación. El administrador necesita
   crear roles, otorgar permisos sobre `draws` y cambiar al rol propietario. Usar primero
   un clúster de ensayo independiente. Los nombres de roles se comparten entre bases
   de un clúster. Examinar los permisos existentes de `public`, propietarios y privilegios
   por defecto. No debe haber creadores de objetos sin confianza en ese esquema.
   El instalador revoca CREATE de PUBLIC en dicho esquema. Revisar el efecto sobre
   otras aplicaciones antes de instalar. Un clúster compartido requiere adaptación
   por el administrador.
4. Con los procesos de escritura detenidos, ejecutar una sola vez por destino limpio.

```bash
psql -X -v ON_ERROR_STOP=1 -d service=ll_admin -c "SELECT current_database(), current_setting('server_version'), count(*), max(draw_id) FROM public.draws"
psql -X -v ON_ERROR_STOP=1 -d service=ll_admin -f sql/07_install.sql
psql -X -v ON_ERROR_STOP=1 -d service=ll_admin -f sql/07_logins.sql
```

El último archivo es opcional cuando ya se dispone de identidades individuales
equivalentes. Crea seis cuentas sin contraseña asignada. Configurar la autenticación
local segura o usar `\password piloto_generator` y el equivalente para cada cuenta
desde una sesión administrativa interactiva. No poner secretos en comandos,
archivos del proyecto o servicios de ejemplo.

El instalador rechaza objetos prospectivos preexistentes. Aplica en orden
`07_roles.sql`, `07_prospective_predictions.sql` y `07_grants.sql`. Cada fase
tiene su propia transacción. Si falla una, detener la activación y revisar las fases
ya confirmadas. Una vez corregida la causa, ejecutar únicamente las fases pendientes,
usando `SET ROLE lottolab_owner` en la misma sesión para el esquema y los permisos.
No eliminar registros ni reinstalar a ciegas. Ante un incidente posterior detener
escritores, conservar evidencias y ensayar la reparación en una copia.

## Servicios y comprobaciones de permisos

En el archivo de servicios de libpq del usuario, normalmente `~/.pg_service.conf`,
configurar los siguientes perfiles con la misma base y un usuario distinto por tarea.
Se puede seleccionar otro archivo mediante `PGSERVICEFILE`. Para contraseñas usar
el almacén de libpq con permisos 0600. En conexiones remotas verificar TLS y el nombre del servidor.

| Servicio propuesto | Usuario | Grupo de permisos |
|---|---|---|
| ll_sync | piloto_sync | lottolab_sync |
| ll_calendar | piloto_calendar | lottolab_calendar |
| ll_generator | piloto_generator | lottolab_generator |
| ll_verifier | piloto_verifier | lottolab_verifier |
| ll_evaluator | piloto_evaluator | lottolab_evaluator |
| ll_dashboard | piloto_dashboard | lottolab_dashboard |

Ejemplo de una sección, sustituyendo los campos entre ángulos por los del destino.

```ini
[ll_generator]
host=<servidor>
port=<puerto>
dbname=<base>
user=piloto_generator
```

El propietario `lottolab_owner` carece de inicio de sesión. No concederlo a los
usuarios operativos. La CLI comprueba la pertenencia exclusiva a un grupo para las
escrituras prospectivas. El sincronizador puede añadir filas y enriquecer solo
metadatos. El dashboard tiene lectura de sorteos y vistas. La función de bloqueo
del sincronizador no concede mantenimiento general de tablas. Comprobar ACL, membresías
heredadas y ausencia de permisos extra de escritura o DDL en los perfiles reales.

```bash
psql -X -v ON_ERROR_STOP=1 -d service=ll_generator -c "SELECT experiment_id, first_draw_id, margin_minutes, definition FROM public.prospective_experiments"
psql -X -v ON_ERROR_STOP=1 -d service=ll_generator -c "SELECT (SELECT count(*) FROM public.prospective_calendar), (SELECT count(*) FROM public.prospective_batches), (SELECT count(*) FROM public.prospective_predictions), (SELECT count(*) FROM public.prospective_confirmations), (SELECT count(*) FROM public.prospective_evaluations)"
LOTTO_DB_SERVICE=ll_dashboard python -m scripts.predicciones_prospectivas historial
```

Esperar una definición v1 con inicio 16907 y margen 15, cinco conteos en cero y
ningún registro en el historial. Si alguna comprobación falla, detener el piloto.

## Primer ciclo

Ejecutar cada paso por separado y revisar su salida. Las simulaciones no escriben
en PostgreSQL. Las consultas web sí archivan evidencia local. Las escrituras requieren
`--apply`. No continuar si hay errores, huecos, discrepancias o evidencia dudosa.

```bash
LOTTO_DB_SERVICE=ll_sync python -m src.data_sync --dry-run
LOTTO_DB_SERVICE=ll_sync python -m src.data_sync --apply
LOTTO_DB_SERVICE=ll_calendar python -m scripts.predicciones_prospectivas registrar-calendario --dry-run
LOTTO_DB_SERVICE=ll_calendar python -m scripts.predicciones_prospectivas registrar-calendario --apply
LOTTO_DB_SERVICE=ll_generator python -m scripts.predicciones_prospectivas proximo
LOTTO_DB_SERVICE=ll_generator python -m scripts.predicciones_prospectivas generar --dry-run
LOTTO_DB_SERVICE=ll_generator LOTTO_VERIFIER_SERVICE=ll_verifier python -m scripts.predicciones_prospectivas generar --apply
LOTTO_DB_SERVICE=ll_dashboard python -m scripts.predicciones_prospectivas historial --limite 8
LOTTO_DB_SERVICE=ll_dashboard python -m streamlit run dashboard/app.py
```

Revisar en la [página del juego](https://jps.go.cr/resultados/nuevos-tiempos-reventados)
y la [portada de JPS](https://jps.go.cr/) el último resultado y el turno inmediato.
El extractor lee los campos publicados dentro del HTML, sin ejecutar JavaScript.
Las dos páginas deben coincidir en el resultado anterior, fecha, hora e ID objetivo.
Las horas se interpretan en America/Costa_Rica. Un horario distinto del día anterior
se informa si hay referencia. Nunca se infieren turnos por repetición.

La política local acepta antigüedad inferior a 20 minutos según Date y Age.
Cada verificación dura como máximo cinco minutos y nunca más allá del límite de
antigüedad. Revisar los metadatos y SHA-256 en `data/audit/jps/web/` y conservar
los originales junto con los JSON de sincronización y copias de seguridad. Un cambio
de estructura, una publicación atrasada, un salto de ID o un desacuerdo bloquean
la generación. Volver a sincronizar y verificar. Ninguna ausencia implica cancelación.

El lote y sus ocho estrategias deben quedar visibles y reproducidos antes de la
caducidad de ambas verificaciones y con más de 15 minutos de anticipación.
Las conexiones por servicio limitan espera por bloqueo a 5 s, inactividad en
transacción a 15 s, sentencia a 30 s y transacción a 60 s. Las descargas preceden
al bloqueo. El verificador contrasta el CSV reconstruido, los parámetros, el
manifiesto de archivos y versiones, las muestras, las 100 probabilidades por
estrategia y el Top 10. Admite error absoluto de punto flotante hasta 1e-14.
El recibo guarda huella, hora del servidor, usuario y proceso de la segunda sesión.
Esto acredita visibilidad local después del COMMIT del generador. Depende del reloj,
administradores, servicios y almacenamiento locales. No equivale a un sello externo.

Si se pierde el acuse de COMMIT, la CLI busca el mismo UUID. Ante duda consultar
`historial` y recuperar el lote indicando su UUID como variable de shell `LOTE`.

```bash
LOTTO_DB_SERVICE=ll_verifier python -m scripts.predicciones_prospectivas confirmar --lote "$LOTE" --dry-run
LOTTO_DB_SERVICE=ll_verifier python -m scripts.predicciones_prospectivas confirmar --lote "$LOTE" --apply
```

Un recibo existente se devuelve sin duplicarlo. Sin acreditación oportuna el lote
queda fuera del rendimiento. Si no existe y pasó el margen, registrar la omisión
y pasar al siguiente objetivo verificable. Nunca reconstruir una predicción perdida.

## Evaluación y rectificaciones

Tras la publicación, repetir la sincronización y luego ejecutar lo siguiente.

```bash
LOTTO_DB_SERVICE=ll_sync python -m src.data_sync --dry-run
LOTTO_DB_SERVICE=ll_sync python -m src.data_sync --apply
LOTTO_DB_SERVICE=ll_evaluator python -m scripts.predicciones_prospectivas evaluar --dry-run
LOTTO_DB_SERVICE=ll_evaluator python -m scripts.predicciones_prospectivas evaluar --apply
LOTTO_DB_SERVICE=ll_dashboard python -m scripts.predicciones_prospectivas rendimiento
```

La evaluación automática exige coincidencia del histórico sincronizado y la
publicación web del juego en ID, ganador y hora efectiva, además de coincidencia
con el objetivo. Se trata de dos publicaciones de JPS que pueden compartir origen.
No se atribuye carácter definitivo a ningún valor de `draw_status`. Ante resultados
atrasados, repetir las consultas. Si hay discrepancias, conservar la evidencia
y revisar las publicaciones. La sincronización puede bloquear resultados posteriores
cuando falta un ID. En ese caso consultar de nuevo el rango completo afectado.

Cada decisión es un evento por lote con enlace al anterior. La vista usa el último
estado. Solo puntúan las estrategias de un lote acreditado y evaluado por sorteo
y experimento. K/100 es la referencia teórica, independiente de los aciertos observados.
La uniforme también tiene estadísticas observadas y desempata por número ascendente.

Para revisar, obtener el UUID y el último `evaluation_id` mediante `historial`.
Usar 0 como `REVISION` cuando no existan eventos. Preparar la URL oficial en
`FUENTE`, la ruta del documento original de texto, HTML o PDF en `EVIDENCIA` y
la explicación del operador en `MOTIVO`. Verificar personalmente la autenticidad,
fecha, juego, ID y decisión del documento. Los controles de texto son mínimos.
Una desaparición del calendario nunca basta. Para cancelar un horario, usar
`ESTADO=cancelado`. Para retirar una decisión dudosa, usar `ESTADO=discrepancia`.

```bash
LOTTO_DB_SERVICE=ll_evaluator python -m scripts.predicciones_prospectivas revisar --lote "$LOTE" --revision "$REVISION" --estado "$ESTADO" --fuente "$FUENTE" --evidencia "$EVIDENCIA" --motivo "$MOTIVO" --dry-run
```

Para una evaluación supervisada o corrección, usar el ganador de dos cifras en
`GANADOR` y la fecha y hora efectivas ISO 8601 con desplazamiento en `CELEBRADO`.

```bash
LOTTO_DB_SERVICE=ll_evaluator python -m scripts.predicciones_prospectivas revisar --lote "$LOTE" --revision "$REVISION" --estado evaluado --ganador "$GANADOR" --celebrado "$CELEBRADO" --fuente "$FUENTE" --evidencia "$EVIDENCIA" --motivo "$MOTIVO" --dry-run
```

Tras verificar la simulación, sustituir `--dry-run` por `--apply`. Cada nueva decisión
requiere la revisión vigente. Las decisiones supervisadas requieren otra revisión
humana para modificarse. Si hay reprogramación, documentar la cancelación del
horario anterior y verificar de nuevo ambas fuentes antes de generar. Una corrección
no modifica `draws`. Si contradice el histórico, detener nuevos ciclos hasta conciliarlo
por separado. No corregir el historial a mano para desbloquear el piloto.
