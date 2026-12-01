# LottoLab CR

Aplicación Streamlit para explorar el historial de Nuevos Tiempos de Costa Rica,
revisar su calidad y consultar estimaciones experimentales.

## Ejecutar

1. Instala las dependencias del proyecto:

   ```bash
   python -m pip install -r requirements.txt
   ```

2. Configura `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` y `DB_PASSWORD` en un
   archivo `.env` en la raíz del proyecto. No compartas ni subas ese archivo.
3. Inicia la aplicación desde la raíz:

   ```bash
   streamlit run dashboard/app.py
   ```

La pantalla Inicio concentra el predictor. Si el historial disponible tiene
más de siete días, la aplicación identifica la consulta como demostración y
usa como fecha inicial el día posterior al último registro. Las frecuencias y
estimaciones no demuestran una ventaja predictiva.

## Markov y transiciones

En **Inicio**, elige **Markov** en los ajustes avanzados. La estimación
describe el siguiente sorteo después del último resultado cargado. Usa ese
número como estado inicial y muestra cuántas transiciones válidas parten de él.
La estimación queda vinculada a ese sorteo consecutivo y carece de fecha u hora
asignada. El modelo predeterminado sigue siendo regresión logística.

En **Transiciones**, elige un número para ver sus apariciones, predecesores y
sucesores observados. La frecuencia de sucesores tiene como denominador las
salidas válidas desde ese número. La de predecesores usa las entradas válidas
hacia él. La matriz permite alternar conteos y probabilidades suavizadas.
El aviso de muestra reducida, por debajo de 20 transiciones, es descriptivo.

### Método

La matriz de primer orden contiene 100 orígenes por 100 destinos, del
`00` al `99`. Se ordena por fecha, hora e ID y se cuenta un par adyacente
solo si el ID aumenta exactamente en uno. Se informan las exclusiones por
huecos, datos inválidos y cronología ambigua, incluidos IDs repetidos,
horarios idénticos e inversiones de ID. Los horarios especiales y los días
sin sorteos son compatibles con pares consecutivos. Las apariciones y la
previa bayesiana usan resultados válidos con ID único.

Para el origen (i) y el destino (j), la probabilidad suavizada es
`(conteo[i,j] + λ × previa[j]) / (salidas[i] + λ)`. Una fila sin
observaciones usa la previa completa. La previa uniforme asigna 1 % a
cada número y la bayesiana usa la frecuencia marginal con un pseudoconteo
por número. Se probaron `λ = 10, 30, 100, 300` con ambas previas y se eligió
por menor log loss de validación. La configuración del predictor y del
explorador usa el resultado de esa selección, previa uniforme con `λ = 300`.

### Evaluación cronológica

| Bloque | Sorteos | Uso |
| --- | --- | --- |
| Entrenamiento de desarrollo | #16907–#20954 | Ajuste inicial |
| Validación de desarrollo | #20955–#21966 | Selección del suavizado |
| Prueba histórica reservada | #21967–#23231 | Evaluación fuera de muestra |
| Período adicional | Desde #23232 | Segunda evaluación fuera de muestra |

El protocolo usa ajuste estático y predicción a un paso. Para ambas
pruebas se ajustan los cinco modelos con los datos hasta #21966 y se
mantienen fijos sus parámetros. Cada predicción puede usar como entrada
los resultados ya observados antes del objetivo. Los cinco modelos se
evalúan en los mismos sorteos, con tres predecesores consecutivos
verificables para cubrir las características de los modelos existentes.
Se publican log loss, aciertos y tasas Top 3, 5 y 10, y los empates entre
las posiciones `k` y `k+1`. El ranking desempata por número ascendente y
se informa también la tasa limitada a sorteos sin empate en el corte.

En **Laboratorio** se puede alternar entre la comparación archivada y el
informe con Markov. Para reproducir la comparación con el CSV original y
los JSON locales de auditoría ya descargados, ejecuta desde la raíz.

```bash
python -m scripts.generar_comparacion \
  --csv data/processed/nuevos_tiempos.csv --auditoria-jps data/audit/jps \
  --output /tmp/comparacion_markov_local.csv
```

El comando verifica los hashes y concilia los sorteos solapados por ID,
fecha, hora y número. Con solo el CSV se obtienen los dos bloques
históricos. La ruta predeterminada es `results/comparacion_markov.csv`.
Cada ejecución requiere una ruta de salida libre y se mantiene disponible
`results/comparacion_modelos.csv` como archivo histórico.

El informe local incluye 1.265 sorteos reservados y 992 adicionales. La
referencia uniforme logró menor log loss que Markov en ambos períodos.
La matriz muestra asociaciones históricas y, dada la dispersión entre
10.000 pares posibles, numerosas celdas tienen pocos o ningún caso.

## Sincronizar con la JPS

La CLI consulta el historial oficial de Nuevos Tiempos con GET. Las fechas son
inclusivas. Por defecto, consulta desde la última fecha de `draws`, que vuelve a
revisar para recuperar cualquier sorteo pendiente de ese mismo día, hasta hoy en
Costa Rica. `--block-days` controla el tamaño de cada consulta y tiene un valor
predeterminado de 30. Si la tabla está vacía, indica `--start-date`.

Para comparar un día del historial original, ejecuta una simulación desde la
raíz. Usa en `.env` la conexión del PostgreSQL que quieras consultar.

```bash
python -m src.data_sync --start-date 2025-12-28 --end-date 2025-12-28 --dry-run
```

La simulación usa transacciones de solo lectura en PostgreSQL, funciona con el
esquema original y puede generar archivos locales de auditoría. Omitir el modo
también ejecuta una simulación. Los contadores de nuevos y enriquecidos
muestran los cambios propuestos.

### Controles de calidad y auditoría

La política estricta se aplica a todo el rango. Una discrepancia, un resultado
con ID, fecha, hora o número ganador inválido, un hueco nuevo o un bloque
devuelto como lista vacía `[]` bloquea todo el lote. La CLI emite el informe
y termina con código `2`, tanto en simulación como al pedir `--apply`.
Los errores de API, auditoría o base de datos terminan con código `1`.

El informe separa los huecos que ya existían entre IDs almacenados y quedan
pendientes de los que aparecerían al extender el historial. Los huecos
preexistentes, los días informados con turnos vacíos y los horarios especiales
son compatibles con una sincronización válida. Si faltan sorteos ya
almacenados dentro del rango, se informa una discrepancia. Una lista `[]`
deja un bloque sin días informados. Si un hueco queda fuera del rango
automático, vuelve a consultar esas fechas con `--start-date` y `--end-date`.

La CLI guarda cada cuerpo JSON recibido con HTTP 200 en `data/audit/jps/`,
incluidas las listas vacías y las respuestas JSON que luego se rechazan por
su estructura. El contenido se guarda en los bytes recibidos, sin volver a
serializarlo. El nombre sigue el formato
`<descarga-UTC>_<fechaInicio>_<fechaFin>_<sha256>.json`. Puedes recalcular el
checksum con `sha256sum` y compararlo con el último componente del nombre.
Git ignora ese directorio. Un fallo al archivar interrumpe la ejecución antes
de escribir en PostgreSQL.

### Migración y escritura

Cuando estés listo para autorizar escrituras, ejecuta [la migración](sql/06_draw_sync_metadata.sql)
sobre la base elegida. El script agrega columnas anulables dentro de una
transacción y se puede ejecutar más de una vez. Configura en la terminal
`DB_HOST`, `DB_PORT`, `DB_USER` y `DB_NAME` para la misma base que usará la CLI.
`psql` puede solicitar la contraseña o usar la configuración local de libpq.

```bash
psql -X -v ON_ERROR_STOP=1 \
  --host="$DB_HOST" --port="$DB_PORT" --username="$DB_USER" --dbname="$DB_NAME" \
  --file=sql/06_draw_sync_metadata.sql
```

Prueba primero un rango corto que incluya un día ya almacenado. Repite ese
rango con `--apply` cuando hayas revisado la simulación.

```bash
python -m src.data_sync --start-date 2025-12-28 --end-date 2025-12-29 --dry-run
python -m src.data_sync --start-date 2025-12-28 --end-date 2025-12-29 --apply
```

Para continuar desde la última fecha almacenada, omite `--start-date`. Puedes
limitar el alcance con `--end-date` y ajustar el tamaño de bloque según acepte la
JPS. El cliente espacia las consultas y respeta `Retry-After`. Un bloqueo de
acceso, una respuesta histórica ilegible o el agotamiento de los reintentos
interrumpe la ejecución antes de escribir.

La sincronización identifica cada sorteo por `numeroSorteo` y usa la fecha y
hora de `fecha`. Las marcas con zona se convierten a hora de Costa Rica. Se
guardan por separado el número ganador y el Mega con dos dígitos. Los campos
opcionales ausentes quedan en `NULL`. `prize_multiplier` conserva el valor
numérico de `porcentaje` en la unidad enviada por la JPS. `draw_status` guarda
códigos enteros de `estado` en un `INTEGER`. `valid_until` guarda como
`DATE` el día calendario que aparece en `vigencia`, sea una fecha ISO o una
marca ISO con hora. Los textos de estado sin código entero, las fechas no
interpretables y otros metadatos malformados se reportan y quedan en `NULL`
para evitar conversiones ambiguas. El JSON de auditoría conserva el detalle
original, incluida la hora de vigencia cuando se recibe.

Para enriquecer un sorteo existente deben coincidir su fecha, hora y número
ganador. Solo se rellenan los metadatos nulos y se conserva la descripción
histórica. Los duplicados incompatibles y los conflictos con PostgreSQL
bloquean el lote. La aplicación de un lote conciliado usa una sola
transacción y revierte todas sus escrituras si alguna falla.

`data_source` usa `jps_api` en las filas nuevas y `jps_api_enrichment` en
las filas enriquecidas que carecían de fuente. `synced_at` registra la última
inserción o enriquecimiento por la sincronización. El PDF y CSV originales
permanecen intactos. En la siguiente recarga de Streamlit, una inserción
invalida el historial en caché y la estimación de la sesión.

## Pruebas

```bash
python -m pytest -q
```

Las respuestas de la JPS se simulan. Para incluir las pruebas de integración,
ten `initdb` y `pg_ctl` disponibles y ejecuta la suite como usuario sin
privilegios de root. Las pruebas levantan un PostgreSQL temporal con un socket
privado y crean sus propios esquemas de prueba.

```bash
LOTTO_TEST_LOCAL_POSTGRES=1 python -m pytest -q
```
