# Publicación de LottoLab CR v0.1

## Qué se publica

Hay una sola entrada, `dashboard/app.py`. La página de Inicio usa el motor de
Markov existente y conserva el mismo perfil en ambos modos. El selector Top
recorta una estimación cacheada de diez números. El modelo configurable y
los informes técnicos se consultan en Laboratorio.

| Capacidad | Demo | Local |
|---|---|---|
| Historial de sorteos | JPS, archivo o carga manual | PostgreSQL en lectura |
| Predictor configurable | Markov, uniforme y bayesiano | Todos los modelos |
| Simulaciones | Informe mensual solo con archivo | Ejecución y archivos locales |
| Comparación de modelos | Oculta con muestra o snapshot | Informes agregados archivados |
| Aleatoriedad | Aviso de informe no publicado | Informes privados |
| Agenda y predicciones reales | Sin registros | Vistas del piloto si están instaladas |
| Sincronización y escrituras del piloto | Bloqueadas | CLI, permisos y protocolo del piloto |

La comparación archivada proviene de experimentos históricos anteriores e
independientes de la muestra. Revisar los CSV agregados ya versionados en
`results/` antes de hacer público el repositorio. Revisar también su historial Git.
No subir `.env`, `.streamlit/secrets.toml`, servicios libpq, credenciales, PDF,
CSV originales, evidencias, copias de seguridad ni directorios de trabajo.

## Resultados oficiales

Los [términos de la JPS](https://static.jps.go.cr/terminos-de-uso-y-privacidad)
restringen el uso de dispositivos automáticos en su sitio y reservan derechos
sobre las compilaciones. No se identificó una licencia pública específica para
la API de resultados. Confirmar con la JPS el alcance de las condiciones para
el endpoint de integración, la frecuencia permitida, el uso histórico, la caché,
la atribución, la presentación de resultados y los análisis derivados. Revisar
también la posibilidad de descargar filas desde las tablas del Laboratorio.
Conservar la autorización antes de habilitar la fuente. La opción de configuración
solo declara que el operador ya la ha comprobado.

En Community Cloud se puede definir en el nivel raíz de la configuración
de secretos. El ejemplo mantiene la red deshabilitada.

```toml
LOTTO_MODE = "demo"
LOTTO_PUBLIC_SOURCE = "jps"
LOTTO_JPS_AUTHORIZED = "0"
LOTTO_REFRESH_SECONDS = "300"
```

Sin fuente explícita se usa `synthetic`, incluso si existe una ruta de archivo.
Para cargar un corte aprobado seleccionar `LOTTO_PUBLIC_SOURCE=snapshot` y
`LOTTO_SNAPSHOT`. La comparación histórica archivada se oculta en ambos casos.
Ocultarla no elimina los CSV agregados de Git ni de su historial.

### Consultas bajo demanda

- Mantener `LOTTO_JPS_AUTHORIZED=0` hasta resolver las condiciones de uso de las tres
  publicaciones. Esta autorización se exige en el transporte de la aplicación, las
  herramientas CLI y el piloto. Se conserva el GET histórico
  `https://integration.jps.go.cr/api/App/nuevostiempos/historical`, la portada y la
  página de Nuevos Tiempos. Sin consultas en segundo plano.
- `LOTTO_JPS_RPM` limita las peticiones en una ventana móvil de un minuto
  (20 por defecto, rango 1–120). La cola serializa peticiones por proceso, incluye
  reintentos y suspende las consultas ante 401, 403, 429, 451 o Retry-After positivo
  durante al menos cinco minutos y el plazo mayor indicado por el servidor.
  Los límites y las pausas son de memoria. No ejecutar procesos adicionales ni
  reiniciar para eludirlos. Antes de escalar hace falta coordinación entre instancias.
- El botón comparte comprobaciones concurrentes, conserva el historial y relee
  el último día para detectar omisiones. En público se arranca con 30 días y
  se amplía en bloques de hasta 30 días. Tras un fallo al ampliar se aplaza ese
  bloque durante `LOTTO_REFRESH_SECONDS` (300 por defecto, rango 60–86400).
  En local se contrasta PostgreSQL sin incorporar datos en memoria. Una diferencia
  exige reconciliar primero la base con el procedimiento autorizado.
- La verificación automática exige al menos 1 000 sorteos continuos, antigüedad
  máxima de 24 horas, coincidencia del último ID, instante y ganador en ambas
  páginas, calendario consecutivo inequívoco y margen superior a 15 minutos.
  El verificador prospectivo limita la validez a cinco minutos como máximo.
  Una publicación atrasada, evidencia vencida o divergencia bloquea el cálculo.
  La comprobación acredita el corte, sin registrar predicciones en el piloto.
  Una demora común a todas las fuentes no puede descartarse.
- No hay conmutación automática a una acreditación humana si la JPS falla.
  Las estimaciones históricas se consultan en Laboratorio.

- [Community Cloud aloja las aplicaciones en Estados Unidos y sus IP pueden cambiar](https://docs.streamlit.io/deploy/streamlit-community-cloud/status).
  Una llamada HTTPS desde Python no requiere CORS del navegador. Verificar
  desde una instancia autorizada que el origen de red es aceptado, el TLS
  es válido y se reciben respuestas HTTP 200 compatibles. Contrastar ID, hora y
  número con la [publicación oficial](https://jps.go.cr/resultados/nuevos-tiempos-reventados)
  antes y después de un sorteo. Revisar **Laboratorio → Calidad de datos**.
  Si hay bloqueos, solicitar a la JPS el canal o acceso correspondiente.

## Carga manual

Seleccionar `LOTTO_MODE=demo` y `LOTTO_PUBLIC_SOURCE=manual`. Esta fuente
es independiente de la JPS en vivo, la muestra, los snapshots y PostgreSQL.
La carga por sí sola no acredita vigencia. SQLite queda limitado a este
modo público manual. No se lee como complemento PostgreSQL. Un archivo local
anterior debe mantenerse privado y conciliarse antes de cualquier importación.

En local, `sql/08_manual.sql` es una propuesta de instalación posterior a 06 y 07
para PostgreSQL 17+. Requiere revisión, respaldo y ensayo en clúster desechable.
La función transaccional bloquea el historial, exige continuidad y añade evidencia
y actor en `public.manual_events`. Una excepción revierte el lote completo.
La cuenta de lectura debe pertenecer a `lottolab_dashboard`. Preparar un servicio
libpq separado de mínimo privilegio en la misma base, con el rol `lottolab_manual`
y sin escritura directa en draws. Solo después de validar los permisos y la
identidad del destino se debe definir `LOTTO_MANUAL_SERVICE` en el proceso local.
No compartir la identidad del propietario. Las filas manuales quedan marcadas
como tales y no sustituyen la confirmación independiente del piloto.

### Acreditación administrativa

En Calidad de datos el administrador introduce el ID, número, instante del último
resultado, horario consecutivo confirmado, URL oficial y evidencia. Debe verificar
personalmente el contenido y los derechos. No se descarga la URL ni se autentica
automáticamente el documento. La constancia guarda emisor y sujeto OIDC, evidencia,
hora de comprobación, huella del historial, objetivo y vencimiento. Caduca en un
máximo de cinco minutos o al llegar al margen de 15 minutos. Un cambio del historial
invalida la huella. En local se utiliza cuando el acceso automático está deshabilitado.
En demo manual se identifica la comprobación y se conserva la etiqueta histórica.
La copia CSV no incluye evidencia ni constancias. Después de restaurar debe repetirse
la acreditación. El rol de administrador no debe distribuirse a visitantes.

1. Configurar [OpenID Connect en Streamlit](https://docs.streamlit.io/develop/api-reference/user/st.login)
   con un proveedor único, la URL de retorno del servicio y los secretos privados
   en la sección `[auth]`. Instalar las dependencias de `dashboard/requirements.txt`.
   Definir **antes** de esa sección las variables raíz `LOTTO_ADMIN_ISSUER` y
   `LOTTO_ADMIN_SUB` con los valores exactos de los atributos verificados
   `iss` y `sub` del administrador. Se exige una identidad activa con `exp`
   vigente. Sin configuración no hay acceso administrativo.
2. En **Laboratorio → Calidad de datos**, iniciar sesión y confirmar que se
   verificaron los resultados y sus permisos de publicación. Importar CSV
   UTF-8 de hasta 2 MB con encabezado `sorteo,fecha,hora,numero,procedencia`.
   Usar fecha AAAA-MM-DD, hora HH:MM:SS de Costa Rica, número 00–99 y URL
   HTTPS de la fuente, sin secretos. La URL es declarativa, sin descarga.
   El primer lote fija el inicio. Después solo se aceptan identificadores
   consecutivos y fechas estrictamente crecientes. Un error rechaza todo el lote.
3. En demo manual, **descargar el respaldo CSV después de cada importación** y conservarlo en
   almacenamiento privado duradero fuera del repositorio. El archivo SQLite
   `data/manual/historial.sqlite3` está ignorado por Git y
   [Community Cloud no garantiza que persista](https://docs.streamlit.io/develop/concepts/connections/connecting-to-data).
   Tras un reinicio, verificar el último ID. Si está vacío, reimportar el respaldo
   completo. Si quedan registros, importar solo las filas posteriores al último ID
   comprobado. Para recuperación automática se necesitaría almacenamiento externo
   persistente autorizado, no configurado en esta versión.

## Preparar un corte

Con `LOTTO_PUBLIC_SOURCE=synthetic` se usa `dashboard/fixtures/sintetico.json`.
Para regenerar una copia y verificarla desde la raíz con las dependencias locales,
usar una ruta de salida nueva.

```bash
LOTTO_MODE=local python -m scripts.exportar_snapshot --sintetico --salida data/snapshots/prueba.json
cmp dashboard/fixtures/sintetico.json data/snapshots/prueba.json
```

Para probar un histórico privado en el equipo de desarrollo, sin consultas externas,
ejecutar lo siguiente en un entorno local. La salida predeterminada queda ignorada por Git.

```bash
LOTTO_MODE=local python -m scripts.exportar_snapshot \
  --csv data/processed/nuevos_tiempos.csv --procedencia "Histórico local de Nuevos Tiempos"
LOTTO_MODE=demo LOTTO_PUBLIC_SOURCE=snapshot LOTTO_SNAPSHOT=data/snapshots/historial.json python -m streamlit run dashboard/app.py
```

El exportador conserva únicamente identificador, fecha, hora y número. Ordena por
instante, preserva ceros iniciales, rechaza identificadores repetidos y filas inválidas.
El motor conserva sus reglas de exclusión para horas ambiguas y huecos. El informe
mensual usa el backtesting existente de Markov, perfil predictor, con 500 resultados
iniciales. No incluye predicciones prospectivas.

El JSON v1 contiene procedencia, indicador sintético, último instante en hora de
Costa Rica, cantidad, sorteos y resumen mensual. SHA-256 cubre el contenido sin
el campo `sha256` en JSON UTF-8 con claves ordenadas, separadores compactos y sin
escapar caracteres Unicode. Detecta alteraciones accidentales. La autenticidad y
la autorización de redistribución se verifican por separado. La aplicación admite
hasta 25 000 filas y 2 MB, y bloquea archivos ausentes o inválidos sin buscar una base
de respaldo. Las rutas relativas de `LOTTO_SNAPSHOT` parten de la raíz del proyecto.

## Lista previa a Community Cloud

1. Seleccionar la fuente autorizada o la muestra sintética. No incluir un corte real
   hasta verificar y documentar la autorización para redistribuirlo.
2. Revisar los cambios y archivos nuevos, conseguir aprobación para subirlos a GitHub
   y elegir la rama que contiene la versión completa. No hace falta otra rama de demo.
3. Seleccionar el repositorio, la rama y `dashboard/app.py`. Usar Python 3.14 para
   coincidir con el entorno de desarrollo. Community Cloud busca primero
   [dependencias junto a la entrada](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).
   Confirmar que instala `dashboard/requirements.txt` y verificar el arranque en un entorno limpio.
4. Definir `LOTTO_MODE="demo"` y la fuente correspondiente en el nivel raíz
   de la configuración de secretos de Streamlit. No configurar credenciales SQL.
   Revisar las [opciones de despliegue](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy).
5. Con la muestra, comprobar en escritorio y móvil el indicador sintético, los tres tamaños del ranking,
   los estados vacíos de Historial y Prospectivo real, las 400 evaluaciones simuladas
   y la ausencia de botones de ejecución en Backtesting. Revisar el acceso anónimo
   antes de enlazar desde NanCore.

## Persistencia externa para la versión pública

Comparación de planes gratuitos consultados el 28/12/2026. Revalidar cuotas
y condiciones antes de elegir. Ningún servicio está contratado ni configurado.

| Alternativa | Costo y límites publicados | Seguridad propuesta | Complejidad |
|---|---|---|---|
| [Neon](https://neon.com/pricing) | USD 0, 1 GB y 5 GB de salida por proyecto, 100 horas de cómputo CU mensuales por proyecto | TLS verificado, roles PostgreSQL separados, secretos solo en servidor | Baja a media. Permite reutilizar el diseño transaccional y requiere añadir controlador al entorno público |
| [Supabase](https://supabase.com/pricing) | USD 0, 500 MB de base, 5 GB de salida, dos proyectos activos, pausa tras una semana sin actividad | Roles y políticas de acceso por fila si se expone la API, credenciales privilegiadas solo en servidor | Media. Interesante si se desea integrar identidad y almacenamiento de documentos |
| [Cloudflare D1](https://developers.cloudflare.com/d1/platform/pricing/) | USD 0, 5 GB totales, 5 millones de filas leídas y 100 000 escritas al día | Encapsular en servicio autenticado, limitar permisos y validar operaciones en servidor | Alta. Requiere adaptar la integración y las transacciones al servicio remoto |

La primera opción para evaluar es Neon con una base pública independiente.
El despliegue sintético debe seguir sin controlador PostgreSQL. Separar las evidencias
privadas de los datos de consulta pública, definir retención y cifrado, dimensionar
cuotas por tráfico real y verificar exportación y restauración en una prueba aislada.
No replicar datos reales sin autorización de uso y redistribución.
