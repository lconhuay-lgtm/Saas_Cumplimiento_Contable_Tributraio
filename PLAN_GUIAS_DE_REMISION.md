# Guías de remisión: factibilidad, arquitectura y plan

Plan armado el 07/12/2026 a partir del script de prueba del usuario (consulta de una GRE emitida por la API
de SUNAT), de lo que ya funciona en el módulo **Comprobantes de pago** (`PLAN_COMPROBANTES_DE_PAGO.md`) y de
una búsqueda en la web. **Todavía no se probó nada contra SUNAT desde la app**: lo marcado "por verificar"
se confirma en la Fase 0.

**En una frase:** el módulo es factible y puede reusar casi todo lo de Comprobantes (ingreso a SUNAT sin
Chrome, robot por RUC, archivos, ZIP del mes / varios meses / año, panel, avisos). La diferencia de fondo es
**de dónde sale la lista**: las guías **no están en el SIRE**, así que la lista mensual de guías emitidas y
recibidas tiene que salir de la opción **Consulta de GRE** del Menú SOL (búsqueda masiva por período). Esa
es la primera cosa que hay que confirmar.

---

## 1. Qué se sabe de SUNAT

| Fuente | Qué entrega | Estado | Uso en el módulo |
|---|---|---|---|
| **API `api-cpe.sunat.gob.pe/v1/contribuyente/gre/comprobantes/{ruc}-{tipo}-{serie}-{numero}`** | JSON completo de una guía (emisión, traslado, partida y llegada, bienes, vehículo, conductor, estado, baja) | Funciona en el script del usuario con token OAuth de **credenciales API** del Menú SOL | **Datos de cada guía** |
| Rutas de archivos de la misma API (`/xml`, `/exporta?tipo=xml`, campo base64 dentro del JSON) | XML (¿y PDF / CDR?) | El script las prueba a ciegas: **por verificar** cuáles existen | Archivos |
| **Consulta de GRE** del Menú SOL (Empresas > Guía de Remisión Electrónica > Consulta de GRE) | GRE **emitidas** o **recibidas**, búsqueda **individual o masiva** (por período, serie, número, RUC); ver la guía y bajar **PDF y XML** | Lo dicen manuales de terceros; código de opción y API interna **por verificar** | **Lista del mes** (lo que el SIRE es para Comprobantes) |
| Barrido por números (lo que hace el script: serie EG07 del 400 al 700) | Las guías que existan en ese rango | Funciona, pero solo para emitidas de una serie conocida; cuesta una consulta por número | Plan B para emitidas |
| Servicios de terceros (json.pe, macros de Excel) | XML / PDF de guías por un pago | Usan la misma SUNAT por detrás | **Descartados**: mandan la Clave SOL y los datos del cliente a un tercero |

Cosas sabidas que cambian el diseño:

- **Tipos de guía:** 09 = GRE remitente, 31 = GRE transportista. Series del portal SUNAT empiezan con **EG**;
  las de sistema propio, **T###** (remitente) y **V###** (transportista).
- **Quién la ve:** remitente, transportista y destinatario. Para la empresa: **emitidas** (es remitente o
  transportista) y **recibidas** (es destinataria).
- **Token:** el script usa `client_id` / `client_secret` de credenciales API creadas en el Menú SOL. Eso
  obligaría a crear credenciales en cada empresa. La app ya saca un token (JWT, scope `api-cpe`) desde la
  sesión SOL, sin Chrome, para la Nueva Consulta de comprobantes (`app/cpe_sunat.py`). **Por verificar** si
  ese mismo token sirve para `/gre/` o si la pantalla Consulta de GRE da el suyo, igual que la 11.38.
- **Anuladas:** el script excluye las que traen `baja` o `codEstado` 02 / 99 o "baja/anul" en `desEstado`. Se
  aplica la misma regla que en Comprobantes (7247d98): **no se bajan sus archivos**, no entran al ZIP y salen
  en el resumen con su estado.
- **Sin montos:** las guías no tienen total; lo que importa es fecha de traslado, motivo, partida, llegada,
  peso, vehículo, conductor y el comprobante relacionado.

---

## 2. Qué debe hacer el módulo (pedido del usuario)

1. Ver las guías **emitidas y recibidas** de cada empresa, mes a mes.
2. Abrir su **PDF**, bajar su **XML**, su **CDR** (si SUNAT lo da) y el **JSON** con los datos de SUNAT.
3. **Obligatorio:** descargar un ZIP del **mes, de varios meses o del año**, eligiendo PDF / XML / CDR / JSON
   y con un resumen CSV.
4. Lo mismo que Comprobantes: robot de madrugada, "Traer de SUNAT", barra de avance plegable, panel de todas
   las empresas con lo que el robot hace ahora, ZIP de todas las empresas, aviso global cuando el ZIP está
   listo, datos compartidos por RUC entre estudios.

---

## 3. Matices frente a Comprobantes de pago

| Tema | Comprobantes | Guías |
|---|---|---|
| Lista del mes | SIRE (propuesta / preliminar) | **Consulta de GRE masiva** por período (por verificar); plan B: barrido de series emitidas |
| Libros | Ventas / Compras | Pestañas **Emitidas** (remitente), **Recibidas** (destinataria) y **Transportista** (guías 31 que emite la empresa como transportista) |
| Archivos | PDF, XML (con CDR), CDR | PDF, XML, CDR **y JSON** (los datos de SUNAT como archivo; en el ZIP solo si se marca) |
| Si SUNAT no da el PDF | Reporte de la consulta anterior | PDF propio armado con el JSON ("representación", sin validez), como el reporte |
| Columnas de la lista | Fecha, comprobante, contraparte, total | Fecha de emisión y de traslado, guía, destinatario o remitente, motivo, partida → llegada, peso |
| Detalle | Ítems y totales | Bienes (cantidad, unidad, descripción), vehículo, conductor, documentos relacionados |
| Anuladas | Estado SUNAT 1 / 2 | `baja` / `codEstado` (códigos por verificar) |
| Cruce | — | Guía ↔ factura (la guía cita la factura y la factura cita la guía): Fase 5, solo con lo ya guardado |

---

## 4. Arquitectura propuesta

**Tablas propias** (una migración Alembic): `gre_guias` y `gre_archivos`, con la misma forma que
`cpe_comprobantes` / `cpe_archivos` (ruc, rol, tipo, serie, número, periodo, fecha_emision, fecha_traslado,
ruc_emisor, doc_contraparte, nombre_contraparte, motivo, estado_sunat, estado_consulta, intentos, datos JSON;
archivos pdf / xml / cdr / json con estado, referencia, sha256). **Por qué no meterlas en las tablas de
comprobantes:** Comprobantes cruza con el SIRE y con la Liquidación en vivo por RUC y periodo; mezclar
guías ahí obliga a filtrar en cada consulta y un olvido ensucia la liquidación.

**Código compartido** (se extrae, no se copia):

- `app/cpe_sunat.py`: ingreso SOL y token; se agrega `ClienteGre` con los reintentos ante 500.
- ZIP: `_volcar_ruc`, `carpeta_de_empresa`, ZIP en segundo plano y ZIP masivo pasan a un helper común que
  recibe "cómo listar" y "qué archivos".
- Frontend: `VentanaDescarga`, `AvisosZip`, `TrabajosContext` (zips) y la barra de avance reciben el módulo
  por props; las páginas de Guías son nuevas: `/guias` (panel) y `/empresas/[id]/guias`.

**Robot:** el mismo eslabón de la cadena de Comprobantes (`cpe:cadena`), que por cada RUC baja primero los
comprobantes y después las guías con la **misma sesión SOL**. Así no se abre un segundo ingreso por RUC
(SUNAT limita las sesiones por RUC: es lo que causaba el aviso "no hay cupo") y la pausa por clave rechazada vale para los dos.

**Almacenamiento:** `gre/{ruc}/{periodo}/...`. Por el tamaño de un comprobante (~15 KB con todo) se estima
lo mismo por guía; la Fase 0 cuenta cuántas guías hay.

**Datos por RUC:** como Comprobantes: un robot por RUC, lo ven todos los estudios con la clave validada.

---

## 5. Fases

Cada fase termina con pruebas en el servidor de pruebas, vista previa, commit y **OK separado para
desplegar**.

| Fase | Qué | Resultado | Tamaño |
|---|---|---|---|
| **0. Exploración (solo lectura, con permiso)** | Con MISKY (tiene EG07) y una empresa con guías recibidas: (a) ¿el token de la sesión SOL sirve para `/gre/comprobantes/{id}`? (b) código de la opción Consulta de GRE y su API interna para la **lista masiva** emitidas / recibidas por período; (c) rutas reales de PDF, XML, CDR y su formato; (d) campos de anulación; (e) cuántos meses atrás deja consultar; (f) **conteo de guías por mes** de las 50 empresas con Liquidación activa | Sección "Estado de la Fase 0" en este plan y memoria. Si no hay lista masiva: decidir plan B | 1 día |
| **1. Datos y robot** | Tablas y migración; `ClienteGre`; lista del mes (emitidas y recibidas); bajar datos y archivos con reintentos; anuladas sin archivos; eslabón en la cadena nocturna y "Traer de SUNAT" de una empresa; pruebas | Las guías del mes quedan guardadas por RUC | 2-3 días |
| **2. Pantalla de la empresa** | `/empresas/[id]/guias`: pestañas Emitidas / Recibidas / Transportista, filtros (tipo 09 / 31, estado, búsqueda), chips PDF / XML / CDR / JSON, detalle (traslado, partida → llegada, bienes, vehículo, conductor, comprobante relacionado), barra de avance plegable; entrada en el menú | El estudio ve y abre cada guía | 2 días |
| **3. Descargas (obligatorio)** | Ventana Descargar: mes, varios meses o año; PDF / XML / CDR marcados por defecto y JSON solo si se marca; resumen CSV con columnas de guía y estado SUNAT; ZIP en segundo plano con aviso global | ZIP del año por mes, carpetas Emitidas / Recibidas / Transportista | 1-2 días |
| **4. Panel del módulo** | `/guias`: todas las empresas, qué hace el robot ahora, avance, "Traer de SUNAT" de todas, ZIP de todas las empresas | Igual que el panel de Comprobantes | 1 día |
| 5. Cruce con comprobantes | Guías sin factura y facturas que citan una guía que no aparece. Se calcula **solo con lo ya guardado** (datos de guías y JSON / XML de comprobantes), sin llamadas extra a SUNAT, en un trabajo de baja prioridad después de la cadena; se guarda el resultado por RUC y mes y la pantalla solo lo lee | Aviso en la empresa | 1-2 días; se hace si la Fase 0 muestra un volumen manejable |

---

## 6. Riesgos

- **La API de GRE no está documentada para consultas**: los nombres de rutas salen del script y de la
  pantalla de SUNAT; pueden cambiar. Las pruebas guardan las respuestas reales para detectar cambios.
- **Sin lista masiva** (si la Fase 0 no la encuentra): las emitidas salen por barrido de series (lento: una
  consulta por número) y las recibidas solo desde las facturas que citan guías. Hay que decidirlo con datos.
- **Errores 500 al azar** como en Comprobantes: reintentos y "emisor que siempre falla".
- **Sesiones SOL por RUC**: por eso las guías van en el mismo eslabón que los comprobantes.
- **Guías antiguas**: SUNAT puede no dar las de más de N meses (en comprobantes es pedido aparte).
- **Credenciales:** la app no pide `client_id` / `client_secret`; usa la Clave SOL que ya está guardada y
  cifrada. Nada de claves en scripts ni en el repositorio.

---

## 7. Decisiones del usuario (07/12/2026)

1. **Tablas propias** para guías (`gre_guias`, `gre_archivos`).
2. Histórico **desde enero 2026**.
3. Las guías como **transportista** van en una **pestaña aparte** (y su carpeta aparte en el ZIP).
4. El **JSON** va en el ZIP **solo cuando se marca**.
5. **Fase 5 (cruce guía ↔ factura): sí, si es posible y no satura la aplicación.** Por eso se calcula con
   lo ya guardado, fuera de horario y una vez por RUC y mes; si la Fase 0 muestra volúmenes que lo hagan
   pesado, se replantea antes de construirla.

---

## Estado de la Fase 0 (07/12/2026)

Pruebas solo de lectura (GET) desde el servidor, con permiso del usuario, con MISKY SONKO (20494056934) y
el conteo de un mes en las empresas con Liquidación activa. Scripts en `~/exploracion/gre*.py` del servidor.

**Ingreso:** la opción del Menú SOL **62.1.5.1.1 "Consulta de GRE"** (pestaña 62 "Guía de Remisión
Electrónica") redirige a `e-factura.sunat.gob.pe/app/contribuyentems/registro/comprobantes/gre/cpe/loader/
consultagre.html?token=...`, igual que la 11.38. Ese token (sacado sin Chrome, con `sesion_sol`) abre la API de
guías. **El token de la 11.38 no sirve** para `/gre/` (401): cada módulo usa su propio token.

**Cabeceras:** además de `User-Agent` de navegador, la descarga de archivos **exige `sec-fetch-mode: cors` y
`sec-fetch-site: same-site`**; sin ellas SUNAT corta la conexión a los 0,9 s (la lista y el detalle no las piden).

**API (base `https://api-cpe.sunat.gob.pe/v1/contribuyente/gre/comprobantes`):**

| Uso | Llamada | Respuesta |
|---|---|---|
| **Lista** (búsqueda masiva) | `GET ?numRucEmisor=&numRucReceptor=&codCpe=09\|31&numSerie=&numCpe=&fecEmisionIni=aaaa-mm-dd&fecEmisionFin=aaaa-mm-dd&codEstado=&codSubEstado=&rangoHoras=&page=1&per_page=100&tipBusqueda=2` | `{paginacion: {totalRegistros, page, per_page}, items: [{rucEmisor, rucReceptor, codCpe, desCortaCpe, numSerie, numCpe, fecEmision "dd/mm/aaaa hh:mm", codEstado, desEstado, codSubEstado, desSubEstado, cantGreXEvento, docGrePorEvento}]}` |
| Detalle | `GET /{rucEmisor}-{codCpe}-{serie}-{numero}` | JSON completo: `emision` (fecEmision, desQr...), `emisor`, `traslado` (motivo, modalidad, fecInicioTraslado, placa, peso bruto, `bien[]`), `receptor`, `remitente`, `docRelacionado[]` (p. ej. la factura FE01-92), `baja`, `codEstado`, `desEstado` |
| PDF | `GET /{id}/descarga/pdf` | `{"pdf": base64}` (~4 KB) |
| XML | `GET /{id}/descarga/xml` | `{"xml": base64}` (DespatchAdvice, 9-15 KB; algunos en ISO-8859-1) |
| CDR | `/{id}/descarga/cdr` | **404: la consulta no entrega CDR de guías** |
| PDF sin token | `emision.desQr` (`e-factura.sunat.gob.pe/v1/contribuyente/gre/comprobantes/descargaqr?hashqr=...`) | PDF directo: respaldo si falla la descarga |
| Rango de horas | `GET /parametros?numParametro=` (parámetro RANGO_HORAS_CONSULTA_MASIVA) | Lista "id\|hora" para `rangoHoras` |

**Reglas de la lista (errores 422):**
- `1020/1021`: fechas en formato `aaaa-mm-dd`.
- `2026`: **máximo 30 días por consulta** (un mes de 31 días se parte en dos).
- `2021`: **máximo 100 guías por consulta**; si hay más, se acota el rango (por días) o con `rangoHoras`.
- `2023`: la fecha no puede ser futura.
- Deja consultar al menos desde **enero 2025** (MISKY 01/2025: 11 emitidas, 33 recibidas).

**Lo que trae cada rol** (pantalla de SUNAT: "emitidas como remitente o transportista (emisor) y recibidas
como destinatario o transportista (receptor)"):
- Emitidas 09 (remitente) con `numRucEmisor` = la empresa; 31 (transportista) igual con codCpe 31.
- Recibidas con `numRucReceptor` = la empresa (09 y 31).
- **Guías propias** (emisor = receptor, traslados entre locales): salen en emitidas **y** en recibidas → se
  guardan una vez.
- **Bajas:** `codEstado` "02" "Baja" con subestado (p. ej. "Con baja - Antes de iniciar el traslado"). Activas
  "01" "Emitido". Las bajas no bajan archivos (regla de Comprobantes).

**Volumen MISKY 2026 (por mes, emitidas 09 / recibidas 09 / emitidas 31 / recibidas 31):** ene 12/28/5/11,
feb 30/57/46/10, mar 143/21/24/5, abr 101/9/4/5, may >100 en una quincena, jul 24/44/23/8, ago 95/44/10/10,
sep 85/24/5/5, nov 14/5/0/0. Unas 100-300 guías al mes; con PDF + XML ~15-20 KB por guía.

**Ajustes al plan por lo encontrado:**
- **CDR:** la API no lo da. El módulo ofrece **PDF, XML y JSON**; el CDR queda fuera (se informa en pantalla).
- **Lista por tramos:** el robot pide cada mes en tramos de ≤ 15 días; si SUNAT dice que hay más de 100, parte
  en días y, si un día pasa de 100, usa `rangoHoras`. Paginación `page` por si acaso.
- **Token propio** de la opción 62.1.5.1.1 (`obtener_token` recibe la opción), con la misma sesión SOL que
  Comprobantes en el mismo eslabón.
- **Cruce guía ↔ factura (Fase 5):** el detalle de la guía ya trae `docRelacionado` con la factura: el cruce
  sale de datos ya guardados, sin llamadas extra.

**Conteo de noviembre 2026 (50 RUC con Liquidación activa, ~15 s por RUC):**
- **30 RUC sin guías** en el mes; **3 sin ingreso** (CONVERSIONES SAN JOSE, Jhoitec, MAUTEK: clave que SUNAT
  no aceptó hoy, ya se ven así en Comprobantes).
- Con guías (emitidas 09 / recibidas 09 / recibidas 31): **CORPORACION CARTER** más de 100 emitidas **en un
  solo día** (necesita `rangoHoras`), **GRUPO HIBRO** 418 / 39 / 23 (33 bajas), **MOLICHUYA** 75 / 114 / 16
  (73 son propias, salen en los dos lados), **BASCAT** 67 / 6 / 1, MISKY 14 / 5, y 12 RUC más con 1 a 24.
- Ninguna emitió guías como transportista (31) en noviembre; MISKY sí en otros meses (hasta 46 en febrero).
- Total estimado: **unas 800 guías al mes sin CARTER**, y CARTER puede sumar varios miles. A ~1,3 s por archivo
  y 2 archivos por guía, 800 guías son ~35 minutos de robot al mes; el histórico desde enero 2026 (~11 meses)
  serían unas 7 horas repartidas en varias noches, más CARTER aparte. Espacio: ~20 KB por guía → ~200 MB al año
  sin CARTER.

**Conclusión:** la Fase 0 confirma el plan. Hay lista por período (con tramos de ≤ 30 días y ≤ 100 guías),
PDF y XML de emitidas y recibidas, y la factura relacionada en los datos. Lo único que no existe es el CDR.
Lo siguiente es la Fase 1 (tablas, cliente de la API, lista mensual por tramos y robot), con CARTER como caso de
prueba de volumen.

---

## Estado de la Fase 1 (07/12/2026)

Hecho y probado en el servidor de pruebas (240 pruebas, 5 nuevas en `tests/test_gre.py`). **Aún sin desplegar.**

- **Tablas** (migración `0051`, solo tablas nuevas: se aplica con los workers en marcha): `gre_guias` (una fila
  por guía y RUC, rol emitida / recibida, `propia`, contraparte, motivo, fecha de traslado, estado SUNAT y el
  JSON completo en `datos`), `gre_archivos` (PDF y XML: pendiente / ok / no_existe / error / anulado) y
  `gre_listas` (qué mes de qué RUC se leyó y cuándo).
- **`app/gre_sunat.py`**: `ClienteGre` con token propio de la 62.1.5.1.1, cabeceras `sec-fetch-*`, reintentos
  ante 500, `Saturado` cuando SUNAT dice "más de 100", lista paginada, detalle, PDF / XML y respaldo del PDF por
  el enlace del QR.
- **`app/gre.py`**:
  - Lista del mes en dos quincenas por cada búsqueda (emitidas 09 y 31, recibidas 09 y 31). Si una pasa de
    100: se parte por días, luego en los 6 bloques de 4 horas, luego por las series que ya usó el RUC y, si aún
    pasa, se completa **barriendo números** de esa serie desde la última guía conocida (caso CARTER). Si el
    barrido se corta por tiempo, la lista queda marcada para el siguiente eslabón.
  - Guías propias una sola vez (como emitida). Bajas: datos sí, archivos no ("anulado").
  - Por cada guía: detalle, PDF y XML, con hasta 5 intentos; si el PDF falla, sale del QR.
  - Robot: mismo eslabón de la cadena de Comprobantes (primero los comprobantes del RUC, luego sus guías). Cada
    noche marca los meses nunca leídos desde enero 2026 y relee los 2 últimos.
- **API** (`/empresas/{id}/guias`): lista del mes por pestaña (`emitidas`, `recibidas`, `transportista`) con el
  avance, `POST /traer` ("Traer de SUNAT" de la empresa) y `GET /{guia}/archivos/pdf|xml` (409 si es de baja).
  Solo con la Clave SOL validada, como Comprobantes. Todavía sin pantalla (Fase 2).

**Límite conocido:** si un bloque de 4 horas pasa de 100 guías de una serie que el RUC nunca usó antes en el
mes ni en lo guardado, esa serie no se ve en ese bloque (no hay forma de saber que existe). En noviembre solo
CARTER satura, y sus series (EG07, TN01) aparecen en los demás días.

**Recibidas de más de 100 (visto con PAME el 07/12):** PAME recibe más de 100 guías en un bloque de 4 horas
los días fuertes de KALLPA y MISKY. Se parten por cada emisor conocido (`numRucEmisor` + `numRucReceptor`) y
luego por su serie. No hay barrido de guías ajenas: un emisor nuevo en un bloque saturado no se vería.

**422 en vez de 404:** una guía o un XML que no existe responde 422 cod 2047 / 2048 (arreglado en `7a93990`).

**Al desplegar:** el primer recorrido arranca en la cadena nocturna siguiente (enero-diciembre 2026 de los RUC
con Liquidación activa: ~7 horas repartidas en varias noches, más CARTER). No hay pantalla todavía, así que no
cambia nada visible para el estudio.
