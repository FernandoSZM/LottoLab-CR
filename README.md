# LottoLab CR · v0.1

Aplicación Streamlit para explorar resultados de Nuevos Tiempos de Costa Rica.
Las estimaciones son experimentales. Una tasa superior al azar en una muestra
no demuestra una ventaja predictiva.

## Arranque rápido

Desde la raíz del proyecto, con un entorno virtual activo, elige una modalidad.
La aplicación lee `LOTTO_MODE` del entorno del proceso antes de acceder a datos.
Si falta, usa `demo`. Cualquier otro valor distinto de `demo` y `local` bloquea
la aplicación. El archivo `.env` se reserva para la conexión local.

### Demo de solo lectura

```bash
python -m pip install -r dashboard/requirements.txt
LOTTO_MODE=demo LOTTO_PUBLIC_SOURCE=synthetic python -m streamlit run dashboard/app.py
```

La muestra incluida contiene 900 resultados sintéticos, sin conexión a la JPS
ni a PostgreSQL. No se incluyen pronósticos prospectivos de ejemplo. Para usar
otro corte y para preparar Community Cloud, consulta la [guía de publicación](docs/publicacion.md).

Para la fuente oficial se usa `LOTTO_PUBLIC_SOURCE=jps`. La consulta bajo demanda
queda desactivada hasta confirmar permisos para acceso, conservación y presentación
pública. No se reemplazan los resultados oficiales con la muestra ante un error.
Consulta [activación y condiciones](docs/publicacion.md#resultados-oficiales).

En **Inicio**, cada clic en **Generar predicción** requiere contrastar el historial
con la JPS autorizada. Si falla, el ranking actual se bloquea. La muestra sintética,
los archivos y la fuente manual ofrecen **Generar estimación histórica**. Navegar o cambiar el Top no consulta la JPS. Para importar un historial
legítimo independiente con control de acceso, consulta [carga manual](docs/publicacion.md#carga-manual).

### Entorno local

```bash
python -m pip install -r requirements.txt
export LOTTO_MODE=local
python -m streamlit run dashboard/app.py
```

Requiere una base PostgreSQL con `draws`. Selecciona un servicio de lectura con
`LOTTO_DB_SERVICE` o utiliza la configuración privada existente en `.env`
(`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`). No subas ese archivo.
El registro prospectivo es opcional para explorar el historial. El arranque no
instala objetos, sincroniza sorteos ni habilita operaciones administrativas.
Los comandos operativos de las siguientes secciones requieren mantener
`LOTTO_MODE=local` en esa terminal y los permisos correspondientes.

En local, las lecturas de Inicio, Laboratorio, backtesting y piloto comparten
`public.draws`. Los informes guardados son cortes históricos. Las herramientas de
análisis solo utilizan archivos como entrada si se pasa `--csv`. El antiguo
complemento SQLite local ya no se consulta. Revisar [operación y acreditación](docs/publicacion.md#carga-manual)
antes de preparar la importación administrativa. No se ejecuta SQL de instalación al arrancar.

La fuente pública predeterminada es sintética. Los accesos JPS permanecen deshabilitados
hasta confirmar los permisos para el histórico, la portada y la página del juego.

## Recorrido

- **Inicio** muestra el último resultado disponible, la fecha de corte y un ranking histórico Top 3, 5 o 10.
  Solo muestra un próximo sorteo si la programación está verificada.
- **Historial** permite filtrar y paginar pronósticos reales por estado y estrategia.
- **Rendimiento** separa la simulación de Markov de las evaluaciones reales por estrategia.
  La curva acumula aciertos y evaluaciones hasta cada mes. En local se usa la ejecución guardada
  más reciente que incluya Markov. Con archivos se usa el informe del propio corte. La fuente JPS en vivo no incluye simulación.
- **Laboratorio** reúne el predictor configurable, las comparaciones, estadística, Markov,
  aleatoriedad, backtesting, auditoría prospectiva y calidad de datos.

## Markov y transiciones

En **Laboratorio → Predictor experimental**, elige **Markov**. La estimación
describe el siguiente sorteo después del último resultado cargado. Usa ese
número como estado inicial y muestra cuántas transiciones válidas parten de él.
La estimación queda vinculada a ese sorteo consecutivo y carece de fecha u hora
asignada. Inicio usa Markov. En el predictor configurable local se conserva la regresión logística como opción inicial.

En **Laboratorio → Cadenas de Markov**, elige un número para ver sus apariciones, predecesores y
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

## Backtesting walk-forward

En **Laboratorio → Backtesting** en modo local, elige las estrategias y el período de evaluación.
**Ejecutar simulación** recorre el historial y guarda la ejecución localmente.
Puedes volver a abrirla en **Ejecuciones guardadas**. La página ofrece
comparación, curvas acumuladas y móviles, y un historial Top 5 de 50 filas
por página. El CSV incluye todos los registros que cumplen los filtros y
puede incluir las 100 probabilidades.

La CLI funciona con el CSV local y puede ampliarlo con la auditoría de JPS
ya descargada y verificada por SHA-256.

```bash
python -m scripts.ejecutar_backtesting --csv data/processed/nuevos_tiempos.csv --auditoria-jps data/audit/jps
python -m scripts.ejecutar_backtesting --csv data/processed/nuevos_tiempos.csv --auditoria-jps data/audit/jps --perfil historico
python -m scripts.ejecutar_backtesting --csv data/processed/nuevos_tiempos.csv --auditoria-jps data/audit/jps \
  --estrategias logistica arboles --desde 2026-11-01 --hasta 2026-11-30
```

Usa `--inicio 0` para empezar en el primer sorteo elegible. El
entrenamiento inicial predeterminado exige 500 resultados observables
anteriores. `--desde` y `--hasta` incluyen esas fechas y permiten usar el
historial anterior al período como entrenamiento. `--reentrenar-cada`
controla la frecuencia de ajuste de los modelos costosos. La CLI
incluye la referencia uniforme y usa solo estrategias rápidas por defecto.

El perfil `predictor` usa los hiperparámetros del predictor principal.
El perfil `historico` reproduce los valores del primer walk-forward.
Ambos comparten el protocolo de reentrenamiento y de mezcla uniforme
del walk-forward. Los parámetros se guardan con cada ejecución.

| Perfil | Intensidad de Markov (previa uniforme) | C de logística |
|---|---:|---:|
| `predictor` (predeterminado) | 300 | 0,00001 |
| `historico` | 100 | 0,01 |

### Protocolo y métricas

- En cada paso se pronostica con el prefijo conocido, se revela el ganador
  y luego se actualiza el historial. La comparación usa objetivos comunes.
  Markov exige un predecesor consecutivo y los modelos ML exigen tres y
  al menos dos clases previas de entrenamiento. Cada estrategia puede
  entrar con menos historial cuando sus datos y las otras estrategias
  seleccionadas lo permiten.
- El mismo instante se resuelve como un bloque indivisible. Sus filas se
  excluyen cuando comparten marca temporal. Las repeticiones de ID y las
  inversiones cronológicas se excluyen al encontrarlas. Los huecos y las
  filas inválidas interrumpen las transiciones y los rezagos. Se
  guardan los motivos de exclusión y los registros sin fecha aparecen
  como datos inválidos, incluso si el período está acotado.
- El bayesiano acumulativo y las ventanas de 100, 250, 500 y 1.000
  observaciones usan un pseudoconteo por número. Una ventana se llena
  gradualmente con los resultados disponibles. El exponencial usa una
  semivida de 250 resultados y el mismo suavizado. Markov actualiza solo
  los pares válidos y emplea la intensidad fijada por el perfil.
- Logística emplea el `C` del perfil y árboles conserva sus parámetros
  estructurales con semilla fija y parada temprana desactivada. Ambos ajustan
  transformaciones y pesos solo sobre ejemplos anteriores al objetivo.
  Mezclan 0,1 % de la distribución uniforme para asignar masa a clases
  aún no observadas. El ajuste cada 100 resultados observados mantiene
  fijos pesos y transformaciones entre ajustes, mientras los rezagos se
  actualizan en cada paso. `--reentrenar-cada 1` ajusta en cada objetivo
  evaluable. Esta corrida usa hiperparámetros fijos y carece de búsqueda
  sobre los objetivos evaluados.
- Se informan aciertos, fallos, rachas descriptivas y tasas Top 1, 3, 5 y
  10, log loss y Brier multiclase como suma de errores cuadrados sobre
  los 100 números. El orden descendente de probabilidad desempata por
  número ascendente. La tasa esperada con desempate aleatorio reparte
  las plazas restantes entre los números que empatan. Las dos tasas
  tienen curvas acumuladas y móviles. Los deltas frente a la referencia
  uniforme usan sus aciertos sobre los mismos sorteos y con la misma regla
  de desempate. Los deltas frente a `K/100` usan una probabilidad teórica fija.
- Los intervalos puntuales de Wilson al 95 % describen los aciertos binarios
  con desempate determinista bajo independencia y probabilidad de acierto
  constante. La dependencia temporal, la heterogeneidad y el reentrenamiento
  pueden alterar la cobertura. Las tasas fraccionarias y las diferencias
  entre modelos quedan como estimaciones descriptivas. También se guardan
  resúmenes por año y horario local. Una evaluación prospectiva requiere
  predicciones registradas antes del sorteo.

### Archivos y rendimiento medido

Cada ejecución queda en `results/backtesting/<id>/`, ignorado por Git.
`predicciones.parquet` contiene el historial y las columnas `p_00` a
`p_99`. Junto a él se guardan las exclusiones, resúmenes y metadatos con
la huella del historial, las versiones, la configuración y la etiqueta
`simulacion_retrospectiva`. Los informes de comparación anteriores
siguen disponibles en **Laboratorio**.

La corrida rápida del perfil histórico procesó 7.317 sorteos y evaluó 6.814 comunes a
las ocho estrategias. Hubo 500 exclusiones iniciales, dos por cronología
ambigua y una por falta de predecesor consecutivo. La simulación tomó
0,80 s y el guardado 0,34 s. La referencia uniforme obtuvo el menor
log loss y Brier en esta corrida. Consulta el
[resumen de la corrida rápida](results/resumen_backtesting_rapido.csv).

La corrida rápida con perfil `predictor` evaluó los mismos 6.814
sorteos en 1,02 s. Uniforme obtuvo log loss 4,60517 y Brier 0,99000,
frente a 4,61676 y 0,99027 para Markov. El Top 5 uniforme fue 5,44 %
con desempate por número ascendente y 5,00 % con desempate aleatorio.
Markov obtuvo 5,02 % y 5,19 %, respectivamente. Las corridas de
Markov y logística con ambos perfiles se compararon sobre 6.812 objetivos.

| Perfil | Tiempo | Log loss uniforme | Log loss Markov | Log loss logística |
|---|---:|---:|---:|---:|
| `predictor` | 41,80 s | 4,60517 | 4,61674 | 4,62609 |
| `historico` | 34,56 s | 4,60517 | 4,67257 | 4,62750 |

Logística y árboles, ejecutados juntos con dos hilos y un ajuste por
modelo en cada muestra, tardaron 8,69 s para 82 objetivos tempranos y
13,70 s para 90 objetivos recientes. Un recorrido completo con ajustes
cada 100 sorteos requeriría unos 69 ajustes por modelo. Extrapolar los
dos tiempos observados da un orden de magnitud de 10 a 16 minutos en
este equipo, sujeto al tamaño creciente del entrenamiento. Esta
estimación procede de las dos pruebas reducidas.

## Laboratorio de patrones

Abre **Laboratorio → Análisis de aleatoriedad** para examinar una corrida,
filtrar las pruebas y descargar su informe. La CLI usa el CSV y,
opcionalmente, los archivos de auditoría ya descargados.

```bash
python -m scripts.analizar_azar --csv data/processed/nuevos_tiempos.csv --auditoria-jps data/audit/jps --permutaciones 4999
```

`--permutaciones` tiene un valor predeterminado de 1999. Con
`--semilla`, `--max-retardo` y `--alpha` se puede reproducir o
adaptar el protocolo. Cada corrida crea un directorio en
`results/azar/<id>/` con informe, metadatos, pruebas, matrices, ventanas
y espectros. Los metadatos guardan la huella del historial normalizado,
las exclusiones, los tramos, la semilla y las versiones de las dependencias.

### Hipótesis y método

- **Uniformidad.** Déficit de entropía de Shannon frente a la distribución
  equiprobable de 100 o 10 categorías, calibrado por simulación multinomial.
  Se informa la estimación de Miller–Madow junto a la entropía observada,
  máxima y normalizada. La corrección es de primer orden y puede superar
  ligeramente el máximo teórico. [Paninski, 2003](https://doi.org/10.1162/089976603321780272)
- **Independencia.** ACF en los retardos 1–60 para números, decenas,
  terminaciones e indicadores de paridad, rango, decena y terminación.
  Los productos y los pares se cuentan dentro de tramos ininterrumpidos.
  Las bandas son puntuales y los p de ACF y Ljung–Box (10, 30 y 60)
  usan aproximaciones de ruido blanco, con el número real de pares por
  retardo y un mínimo de observaciones. Wald–Wolfowitz compara cada
  categoría con su complemento y suma las esperanzas y varianzas por
  tramo. [NIST sobre ACF](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35c.htm),
  [Ljung–Box](https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/ljungbox.htm)
  y [rachas](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35d.htm).
- **Información mutua y transiciones.** Retardos 1, 2, 3, 5, 7, 10,
  15, 20, 30, 45 y 60 para la información mutua y las cuatro combinaciones
  decena/terminación a un paso. Las permutaciones conservan los márgenes
  de cada tramo y la geometría de pares solapados. El efecto de información
  mutua es el exceso sobre la media nula. La entropía condicional corregida
  resta ese exceso a la entropía marginal corregida del destino. Ambas
  correcciones son estimaciones y pueden quedar fuera de los límites
  teóricos, especialmente con tablas dispersas.
- **Estabilidad temporal.** El contraste por año permuta dentro de cada
  horario, el de horario dentro de cada año y el de día de la semana
  dentro de cada combinación de año y horario. Las horas locales se
  agrupan en mediodía (antes de 15:00), tarde (15:00–18:29) y noche
  (desde 18:30). Para las ventanas, la distancia Jensen–Shannon en base 2
  compara dos bloques adyacentes de 100, 250, 500 o 1.000 sorteos dentro
  de un tramo. Se recorre el 10 % del ancho por paso y se calibra el
  máximo sobre todos los cortes de cada contraste. La prueba supone
  intercambiabilidad dentro del tramo.
- **Periodicidad.** El periodograma en sorteos usa el tramo consecutivo
  más largo. Lomb–Scargle usa días transcurridos entre instantes reales
  con muestreo irregular. Los picos son descriptivos.
  [SciPy sobre periodogramas](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.periodogram.html)
  y [Lomb–Scargle](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.lombscargle.html).

Se aplica Holm dentro de cada familia predefinida. Las pruebas Monte Carlo
usan `(extremos + 1)/(réplicas + 1)`. Los p de cada mitad sirven para
examinar estabilidad. Un candidato automático debe pasar Holm en ACF
o información mutua y conservar dirección y evidencia nominal en ambas
mitades. El historial completo y las dos mitades ya fueron explorados.
[Convención de permutación de SciPy](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.permutation_test.html)

### Resultados del historial local

Entre el 2 de enero de 2019 y el 30 de noviembre de 2026 se analizaron
7.315 de 7.317 sorteos. Dos registros con el mismo instante separaron
tramos de 2.312 y 5.003. Con semilla 20261202 y 4.999 réplicas, la
corrida tomó 90,49 s de análisis, 0,07 s de carga y 0,06 s de guardado.

De 1.658 contrastes evaluables, solo pasó Holm el barrido de **decenas
con ventanas de 100 sorteos**. La distancia Jensen–Shannon fue 0,3951
en el sorteo 20311 del 15 de abril de 2023 a las 19:30
(p bruto 0,0024, p Holm 0,0288). La decena 7 pasó de 3 a 18
apariciones y la 4 de 14 a 3. Ambos bloques tuvieron una mezcla casi
idéntica de horarios. Los máximos de las dos mitades dieron p de 0,0018
y 0,2394, y las ventanas de 250, 500 y 1.000 tuvieron p Holm de 1.
El hallazgo queda como **exploratorio**.

La entropía observada del número completo fue 6,63479 de 6,64386 bits
teóricos (p 0,6874, p Holm 1). A un sorteo de distancia, la información
mutua del número completo fue 1,07838 bits frente a 1,06693 bits bajo
permutación, un exceso de 0,01145 bits (p 0,1114, p Holm 1). Las cuatro
transiciones agrupadas tuvieron V de Cramér de 0,033 a 0,037 y p Holm
de al menos 0,8712. ACF, rachas, horario, día y año tampoco pasaron
Holm. El informe de la corrida contiene el detalle de las nueve
familias inferenciales y el CSV conserva todos los resultados.

La evidencia actual favorece mantener la uniforme como referencia y
aplazar nuevas estrategias. El cambio en decenas merece seguimiento
prospectivo con una ventana y umbral fijados de antemano. Una futura
réplica permitiría probar una frecuencia móvil de decenas suavizada
hacia la uniforme, con log loss y Brier como criterios principales.

## Predicciones prospectivas

**Historial** muestra los pronósticos registrados antes del sorteo y su
resultado oficial. Los resultados de **Backtesting** son simulaciones y se
guardan por su cuenta. La auditoría detallada sigue en **Laboratorio → Auditoría prospectiva**.

El experimento inicial `nuevos-tiempos-rapidas-v1` congela las ocho
estrategias rápidas. Markov usa previa uniforme con intensidad 300, la
frecuencia exponencial usa semivida 250 y las frecuencias móviles usan
100, 250, 500 y 1.000 resultados. Los modelos de frecuencia usan un
pseudoconteo por número. Todas las estrategias ven el mismo corte.
El ranking ordena por probabilidad descendente y desempata por número
ascendente. Cualquier versión futura del protocolo requiere otro
identificador de experimento y una definición propia.

### Piloto supervisado

La instalación requiere PostgreSQL 17 o posterior, la migración 06 y servicios
libpq separados. El [procedimiento de instalación, operación y recuperación](docs/piloto-prospectivo.md)
incluye los comandos y los controles que deben revisarse antes de habilitar escrituras.

El piloto compara la programación de las dos páginas oficiales de JPS con el último
resultado sincronizado. Conserva las respuestas en `data/audit/jps/web/` y repite
la verificación antes de generar. El margen del experimento es de 15 minutos.
Una segunda conexión reproduce los cálculos y deja constancia de que pudo leer el
lote ya confirmado. Solo las evaluaciones vigentes de lotes acreditados puntúan.
Las cancelaciones y rectificaciones requieren evidencia y se conservan como eventos.

La CLI prospectiva usa solo lectura por defecto. Las consultas web pueden crear
archivos de auditoría incluso en simulación. El dashboard distingue instalación
pendiente, calendario sin verificar, confirmaciones y resultados.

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
ten `initdb`, `pg_ctl` y `psql` de PostgreSQL 17 o posterior disponibles y ejecuta la suite como usuario sin
privilegios de root. Las pruebas levantan un PostgreSQL temporal con un socket
privado y crean sus propios esquemas de prueba.

```bash
LOTTO_TEST_LOCAL_POSTGRES=1 python -m pytest -q
```
