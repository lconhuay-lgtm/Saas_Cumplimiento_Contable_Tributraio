# Comprobantes de pago: factibilidad, arquitectura y plan

Plan armado el 05/12/2026 con pruebas reales en SUNAT (solo consultas, nada emitido ni enviado) con
**MISKY SONKO** (20494056934) e **INVERSIONES KHASP** (20600759893), desde el servidor de producción.

**En una frase:** el módulo **es factible**. SUNAT entrega por una API interna de su web el comprobante
completo y sus archivos **PDF, XML y CDR**, emitidos y recibidos, en menos de 1 segundo por archivo. Cada
comprobante con todos sus archivos pesa **unos 15 KB**, así que el almacenamiento no es un problema (unos
2,5 GB al año para toda la cartera). Lo delicado es otra cosa: la API **falla al azar** (hay que reintentar),
**no da listas por fechas** (la lista sale del SIRE y de la pantalla de liquidaciones de compra) y conviene
guardar todo **una sola vez por RUC**, porque hoy 18 empresas están registradas en dos estudios.

---

## 1. Qué da cada opción de SUNAT (probado)

| Opción del Menú SOL | Código | Qué entrega | Resultado de la prueba | Uso en el módulo |
|---|---|---|---|---|
| **Nueva Consulta de comprobantes de pago** | 11.38.1.1.1 | Comprobante completo en JSON (emisor, receptor, ítems, totales, documentos relacionados) + PDF, XML y CDR. Emitidos y recibidos. Facturas, boletas, notas, **liquidaciones de compra**, RHE, retenciones y percepciones | 14 de 15 comprobantes bajaron completos con reintentos; la LC E001-488 de KHASP bajó PDF y XML | **Fuente principal** |
| Descarga de Resultados | 11.38.1.1.2 | Pedidos masivos asíncronos: ZIP de XML, ZIP de CDR, Excel. Máximo 10 pendientes por tipo, listos en hasta 24 h | Lista de pedidos leída (MISKY: 0 pedidos). **No se creó ningún pedido** | Histórico y comprobantes antiguos |
| **Consulta de Liquidación de Compra (SEE-SOL)** | 11.5.9.1.3 | **Lista por rango de fechas** con vendedor (DNI y nombre), estado, PDF y XML | KHASP feb-2026: 11 LC (E001-488 a 498); PDF 3 KB y XML 14 KB en 0,3 s, sin errores | **LC del mes en curso** |
| Consulta de Liquidación de compra (SEE-Del contribuyente) | 11.21.1.1.1 | Igual que la anterior, para LC emitidas desde sistema propio | Abre igual | Complemento |
| Consultar Factura y Nota / Consultar Boleta y Nota | 11.5.3.1.2 / 11.5.4.1.4 | Solo pedido masivo que llega por correo | Pantalla vieja; MISKY ya tenía un pedido "en proceso" | No se usa |
| Consultar Factura, Boletas y Notas | 11.9.5.1.1 | Datos de un comprobante informado (sin archivos) | Abre | No hace falta |
| Consultar Envíos de CPE | 11.7.3.1.1 | Estado de envíos rechazados por fecha | Abre | Diagnóstico, opcional |
| Comprobantes de contingencia informados | 11.17.6.1.2 | Lista de comprobantes de contingencia | Abre | Opcional |
| Consulta Simplificada | 11.5.3.1.9 | — | **Pide reCAPTCHA** | **Descartada** |

### 1.1 La API de la Nueva Consulta (11.38)

Es la que usa la propia página de SUNAT (`https://api-cpe.sunat.gob.pe/v1/contribuyente/consultacpe`):

| Para qué | Llamada |
|---|---|
| Catálogos (tipos de comprobante, estados, etc.) | `GET /parametros` |
| Un comprobante | `GET /comprobantes/{rucEmisor}-{tipo}-{serie}-{número}-{filtro}` (filtro 1 = emitido, 2 = recibido) |
| Sus archivos | lo mismo + `/01` PDF, `/02` XML (trae también el CDR), `/03` CDR → JSON con el archivo en base64 |
| Pedidos masivos | `GET /comprobantes/{ruc}/resultado?...` (listar) y `POST /comprobantes/{ruc}/pedidos` (crear) |

Detalles verificados:
- **Permiso:** un token por empresa que se obtiene al entrar con la Clave SOL y abrir la opción 11.38. **Dura 1 hora.** Hoy se consigue con Chrome (60-80 s). Con ese token las llamadas salen **desde Python, sin Chrome**, si se manda la cabecera de un navegador (sin ella SUNAT corta la conexión).
- **Fallas al azar:** la misma consulta da error 500 y al rato responde. En la prueba con hasta 8 intentos, la mayoría salió al 2.º-4.º intento y una al 7.º. Hay que reintentar siempre.
- **Tipos:** las notas usan códigos propios: `F7`/`F8` (nota de factura), `B7`/`B8` (nota de boleta), no `07`/`08`. Falta validar la consulta de notas (dieron 404/500 en las pruebas).
- **Comprobantes del portal SUNAT (series E001, EB01):** tienen XML y PDF, pero **no CDR** (SUNAT responde "No hay resultados": es normal, los emite SUNAT).
- **No hay consulta por rango de fechas** (respondió 404). La lista de qué comprobantes existen sale del SIRE (ya lo leemos) y, para las LC, de la opción 11.5.9.1.3.
- **Comprobantes antiguos:** si la emisión supera cierto número de meses, la página no lo baja directo: crea un **pedido** que se descarga después desde "Descarga de Resultados". Falta medir ese límite.

### 1.2 Tamaños reales (33 archivos bajados)

| Archivo | Tamaño comprimido | Notas |
|---|---|---|
| Datos del comprobante (JSON) | 2-4 KB | Incluye los ítems |
| PDF | 3-5 KB | Representación impresa de SUNAT |
| XML | 4-9 KB | El ZIP trae el XML firmado y el CDR |
| CDR | ~3 KB | Constancia de recepción |
| **Total por comprobante** | **~15 KB** | |

---

## 2. Liquidaciones de compra: propuesta, preliminar y mes en curso

**Lo que pasa hoy:** el sistema **solo lee la propuesta** del SIRE. El cálculo, la revisión de compras y el
crédito fiscal filtran por `fuente == "propuesta"`. Por eso las liquidaciones de compra no aparecen nunca.

**Prueba con KHASP, febrero 2026 (presentado):**

| Fuente del Registro de Compras | Comprobantes | Liquidaciones de compra | E001-488 |
|---|---|---|---|
| Propuesta (lo que leemos hoy) | 2 | 0 | **No** |
| **Preliminar** (lo que la empresa reemplazó y declaró) | 12 | 10 | **Sí** |
| Opción 11.5.9.1.3 (LC emitidas en febrero) | — | 11 | Sí |

Mes en curso (diciembre): la propuesta salió vacía y todavía no hay preliminar.

**Qué hay que hacer:**
1. **Meses presentados:** leer el **preliminar** por la API oficial (manual SIRE Compras v28, servicio 5.40:
   `rce/preliminar/web/registroslibros/{periodo}/exportareportepreliminar`) y que mande sobre la propuesta.
   La regla ya estaba aprobada en la ficha (parámetro 3.3: presentado > preliminar > propuesta), pero no se
   había implementado. El preliminar viene en otro formato (41 columnas en vez de 80): hace falta adaptar la
   lectura. Conviene hacer lo mismo con ventas (RVIE).
2. **Mes en curso:** sumar a la revisión de compras las LC que la empresa emitió en el mes, leídas de la
   opción 11.5.9.1.3 por rango de fechas, marcadas como **"Liquidación de compra (no está en la propuesta)"**.
3. **Diferencia a revisar:** la opción 11.5.9.1.3 muestra 11 LC en febrero y el preliminar trae 10. Hay que
   ver cuál falta (puede estar declarada en otro mes o revertida) y mostrarlo como alerta.
4. El servicio 5.51 (registro generado por periodo) rechazó los códigos de proceso 01 y 02. No hace falta:
   el preliminar ya trae lo declarado.

---

## 3. La misma empresa en varios estudios (datos por RUC)

Medido en producción: **134 empresas = 116 RUC** (123 activas = 105 RUC). **18 RUC están en dos estudios**
y hoy se leen dos veces. Por ejemplo, MISKY SONKO bajó el SIRE dos veces (399 y 447 filas) y su buzón se
revisa dos veces (67 y 82 mensajes).

**Decisión (05/12/2026):**
- **Lo que dice SUNAT se guarda una sola vez por RUC** y lo ven todos los estudios que tienen esa empresa:
  buzón y sus documentos, SIRE, declaraciones, retenciones, cuenta de control, ficha RUC, deudas,
  comprobantes y sus archivos. Antes de lanzar un robot se revisa si otro estudio ya tiene la lectura reciente.
- **Lo que decide cada estudio sigue siendo suyo:** Revisado, decisiones de compras, responsables,
  cartera, notas y alertas leídas.
- **Liquidación en vivo:** si otro estudio ya tiene los datos del RUC, se muestra *"Ya contamos con los datos
  de liquidación en vivo de esta empresa. Puedes activarla directamente"*.
- **Comprobantes de pago:** visible aunque ese estudio no tenga la liquidación activada, si otro la tiene.
- **Condición de seguridad (propuesta):** un estudio ve los datos compartidos solo si **su** Clave SOL de
  ese RUC entró bien a SUNAT al menos una vez. Sin eso, cualquiera podría registrar un RUC ajeno y leer su buzón.
- Si el estudio que aporta las credenciales de la API del SIRE se va, la lectura sigue con las del otro
  estudio si las tiene; si no, se le pide configurarlas.

Esto toca 34 tablas que hoy cuelgan de la empresa. Por eso va como fase propia (Fase 0).

---

## 4. Arquitectura propuesta

```
SIRE (propuesta/preliminar) ─┐                         ┌─> Almacenamiento (local hoy, R2 después)
LC del mes (11.5.9.1.3) ─────┼─> cpe_comprobantes ──> cola de descargas ──> cpe_archivos (PDF/XML/CDR)
Buzón / otros ───────────────┘     (por RUC)          (token 1 h por RUC,        (por RUC)
                                                        reintentos)
                         Pantalla "Comprobantes de pago" (cada estudio ve los RUC de su cartera)
```

**Tablas nuevas (por RUC, compartidas):**
- `cpe_comprobantes`: RUC dueño, rol (emitido/recibido), tipo, serie, número, emisor, receptor, fecha,
  moneda, total, estado en SUNAT, origen (portal, OSE, sistema propio), datos completos en JSON y de dónde
  salió (SIRE, LC, buzón).
- `cpe_archivos`: comprobante, tipo (PDF/XML/CDR), referencia en el almacenamiento, tamaño, huella SHA-256,
  estado (pendiente / ok / no existe / error) e intentos.

**Lector:**
- Un token por RUC cada hora, reutilizado para todas sus descargas.
- Llamadas desde Python con cabecera de navegador, hasta 8 intentos con espera creciente y un ritmo
  moderado (en ~150 llamadas no hubo bloqueo por frecuencia; se medirá).
- "No hay resultados" (422) se guarda como **no existe**; no se reintenta más.
- Dos modos: **a pedido** (el usuario abre un comprobante sin archivos → se baja en segundos) y **programado**
  (de noche, los nuevos del día anterior).
- Comprobantes antiguos: pedidos masivos de "Descarga de Resultados".

**Almacenamiento:** se reutiliza `app/almacenamiento.py` (ya soporta local y S3/R2), generalizado a rutas
`cpe/{ruc}/{periodo}/{tipo}-{serie}-{número}.{pdf|xml|cdr}.zip`.

**Pantalla:** periodo, emitidos/recibidos, tipo, búsqueda por contraparte; cada fila con íconos de PDF, XML y
CDR (bajado / pendiente / no existe); detalle con ítems; descarga del mes completo en ZIP.

---

## 5. Capacidad técnica necesaria

| Recurso | Cálculo | Necesidad |
|---|---|---|
| **Disco** | ~14.000 comprobantes/mes × 15 KB ≈ **210 MB/mes, 2,5 GB/año** (+ ~2,5 GB si se baja un año de historia) | Hoy hay 16 GB libres: alcanza 2-3 años en local |
| **Base de datos** | JSON de 2-4 KB por comprobante ≈ 50 MB/año | Sin cambios |
| **Respaldo de archivos** | El respaldo diario actual solo cubre la base, no los archivos | **Pasar a Cloudflare R2** (10 GB gratis, sin costo de salida) antes de llenar el disco y para no perder archivos si falla el servidor |
| **Llamadas a SUNAT** | 14.000 × 3 archivos × ~2 intentos ≈ 84.000/mes ≈ 2.800/día | Menos de 1 h al día al ritmo de 1 por segundo |
| **Robots (Chrome)** | 105 RUC × 1 ingreso de ~70 s = **~2 h de robot al día** solo para sacar el token | Es la carga más pesada con 2 workers: conviene sacar el token por HTTP (como el "Ir a SUNAT" sin Chrome de ef72175), juntarlo con el ingreso nocturno del buzón, o ambas cosas |
| **RAM / CPU** | Las descargas son HTTP livianas | Sin cambios; el 3er worker sigue recomendado si se amplía el servidor |

**Volumen:** en octubre, de 2.902 ventas, 2.564 fueron boletas, y una sola empresa (HOUSE WORLD TRADE) tuvo
1.037 comprobantes. Bajar todos los archivos de las boletas es lo que más pesa y lo que menos se consulta.

---

## 6. Fases

| Fase | Qué se hace | Días de trabajo | Hito |
|---|---|---|---|
| **1. Compras completas** | Preliminar del SIRE para meses presentados (compras y ventas); LC del mes en curso desde 11.5.9.1.3 en la revisión de compras; alerta de LC que no cuadran | 3 | KHASP febrero muestra sus 10 LC; diciembre muestra las LC del mes |
| **0. Datos por RUC** | Capa compartida por RUC para buzón, SIRE y liquidación; robots que reutilizan lecturas recientes; aviso "puedes activarla directamente"; condición de clave validada | 6-8 | Las 18 empresas repetidas se leen una sola vez |
| **2. Lector de comprobantes** | Tablas, token por RUC, cliente de la API con reintentos, almacenamiento, lectura a pedido y nocturna | 4 | MISKY y KHASP con PDF, XML y CDR de un mes completo |
| **3. Pantalla Comprobantes de pago** | Lista, filtros, detalle con ítems, descargas sueltas y ZIP del mes, visible por RUC compartido | 4 | El equipo la usa con las empresas piloto |
| **4. Histórico y escala** | Pedidos masivos para lo antiguo, token por HTTP, paso a R2, métricas de fallos | 3-4 | Toda la cartera con 12 meses |
| 5. Extras (opcional) | RHE emitidos y recibidos, retenciones y percepciones, guías de remisión | por definir | — |

**Por qué la Fase 1 primero:** corrige un error que ya afecta la liquidación en vivo (en los meses
declarados faltan las LC en compras), es corta y no depende del resto. La Fase 0 va antes que el módulo
nuevo para que este nazca guardando por RUC y no haya que migrarlo después.

---

## 7. Riesgos

- **La API de comprobantes no es un servicio oficial publicado:** es la que usa la web de SUNAT y puede
  cambiar sin aviso. Se mitiga con un canario diario que baje un comprobante conocido.
- **Errores 500 al azar:** cubiertos con reintentos; se guardarán métricas por día.
- **Privacidad entre estudios:** depende de la condición de clave validada (sección 3).
- **Límite de frecuencia desconocido:** no apareció en las pruebas; se empieza con un ritmo prudente.

---

## 8. Decisiones pendientes

1. ¿Se aprueba el orden **Fase 1 → Fase 0 → Fases 2-4**? (Fase 1 ya empezó; falta confirmar el resto.)
2. **Boletas de venta:** decidido el 05/12/2026: **solo a pedido**. Del resto se bajan todos los archivos.
3. **Cloudflare R2:** decidido el 05/12/2026: **cuando el disco pase de cierto uso** (se propone 70 %
   del disco del servidor); hasta entonces, disco local.
4. **Condición de clave validada:** aprobada el 05/12/2026. Solo se comparte lo leído de un RUC con un
   estudio cuya Clave SOL de ese RUC ya entró bien al menos una vez.
5. **Pedido masivo** en "Descarga de Resultados": permiso dado el 05/12/2026 para probarlo con una
   empresa piloto (crea una solicitud visible en el SOL; es solo de consulta).

### Estado de la Fase 1 (05/12/2026)

Hecho y probado (203 pruebas automáticas; build del frontend correcto; prueba real con KHASP):
- Meses **presentados**: se lee el preliminar del SIRE (compras y ventas). En los demás, la propuesta.
- **LC del mes** desde 11.5.9.1.3, en la misma sesión del Menú SOL que retenciones y percepciones, con
  montos del XML. KHASP 02/2026: 11 LC leídas; 10 cuadran al céntimo con el preliminar.
  La **E001-492** (DNI 75337341, S/ 40,391) no está en el preliminar: tiene el mismo monto que la
  E001-498, así que posiblemente fue reemplazada. Hay que confirmarlo con la empresa.
- Cálculo, revisión de compras y resumen usan: preliminar > propuesta + LC (sin duplicar por CAR).
- Vista **Compras del año** (`/cumplimiento/liquidacion/{id}/compras/anual`): mes a mes con su fuente,
  lista de comprobantes, búsqueda, filtro de LC, CSV y botón para leer los meses que faltan.

- **Alerta de LC fuera del preliminar** (`comprobantes_vigentes.lc_fuera_del_preliminar`): LC aceptada
  en el Menú SOL de un mes con preliminar que no aparece en ningún preliminar de la empresa (por CAR; si
  se anotó en un mes posterior, no se avisa). Se muestra en la revisión de compras del mes, en Compras
  del año (aviso con la lista y "+N" en la columna de LC del mes) y en Datos de SUNAT del tablero. El
  cálculo no la cuenta: solo avisa. Limitación: las LC de un mes se leen cuando ese mes se liquida; los
  meses antiguos solo tienen alerta si su LC se leyó antes.

Fase 1 completa.

Scripts de las pruebas: `~/exploracion/` en el servidor (`explorar_cpe_*.py`, `explorar_lc_sol.py`,
`probar_sire_fuentes.py`), resultados en `~/exploracion/cpe_misky/` y `~/exploracion/cpe_khasp/`.

### Estado de la Fase 0 (05/12/2026)

Hecho y probado (209 pruebas automáticas, 6 nuevas en `tests/test_datos_por_ruc.py`; build del frontend
correcto; migración 0048 revisada en SQL). Código en `app/datos_por_ruc.py`.

**Cómo quedó (cambio respecto a la sección 3):** en vez de mover 34 tablas a "por RUC", cada estudio
conserva sus propias filas y **el robot lee SUNAT una sola vez por RUC**. Al terminar bien, el mismo código
que guarda la lectura la aplica a las "hermanas" (la misma empresa en otros estudios) y deja un trabajo
espejo marcado `compartida`. Así lo que decide cada estudio (revisado, leído, decisiones de compras,
notas) sigue igual que hoy, sin migrar datos. Los PDF del buzón no se copian: se reutiliza el mismo archivo.

- **Clave validada:** `empresas.clave_sol_validada_en` se marca cuando la Clave SOL entra bien a SUNAT y se
  borra si SUNAT la rechaza o si el estudio la cambia. La migración la llena con la última lectura correcta
  hecha después del último cambio de clave. Solo se comparte entre empresas con la clave validada.
- **Robots:** el chequeo nocturno, las lecturas de Cumplimiento y la liquidación automática mandan un robot
  por RUC (en la liquidación, de preferencia el de la empresa con API del SIRE propia). Si el buzón de un
  estudio falla, se encola la lectura de las hermanas (`origen="relevo"`).
- **Qué se comparte:** buzón (mensajes y documentos; lo ya leído en SUNAT entra como leído y la historia
  antigua no dispara avisos), estados del SIRE, deudas, declaraciones, detracciones (por tramo) y RxH.
  En liquidación en vivo: los datos leídos de cada fuente para las hermanas que la tienen activada.
- **Liquidación en vivo:** si otro estudio ya tiene los datos, en el panel y en la ficha de la empresa sale
  *"Ya contamos con los datos de liquidación en vivo de esta empresa. Puedes activarla directamente."* Al
  activarla se copian sus datos (evento "datos compartidos"). Si no tiene API del SIRE propia, usa la de la
  hermana mientras esa API funcione.
- **En pantalla:** "Leído por otro estudio" en Datos de SUNAT del tablero y en la actividad del Inicio.

Pendiente o fuera de esta fase:
- Ficha RUC y reporte tributario siguen leyéndose por estudio (son a pedido).
- Las pantallas de deudas, SIRE y declaraciones aún no dicen que la lectura vino de otro estudio.
- "Comprobantes de pago visible si otro estudio tiene la liquidación" se hace con la pantalla (Fase 3).

### Estado de la Fase 2 (05/12/2026)

Hecho y probado (217 pruebas automáticas, 8 nuevas en `tests/test_cpe.py`; migración 0049 revisada en SQL;
prueba real con MISKY y KHASP). Código: `app/cpe_sunat.py` (SUNAT) y `app/cpe.py` (lector y trabajos).

**Lo más importante: el token sale sin Chrome.** Se entra al Menú SOL con la Clave SOL por una petición web
(los mismos campos del "Ir a SUNAT") y se abre la opción 11.38: SUNAT redirige a la página de la consulta con el
token en la dirección. Tarda 3-6 s y no ocupa cupo de robot. A algunas empresas (MISKY) SUNAT les muestra antes
la pantalla "Autenticación de Seguridad"; se continúa sin código, igual que el robot. Con esto desaparece la carga
de ~2 h diarias de Chrome que preocupaba en la sección 5.

- **Tablas por RUC** `cpe_comprobantes` y `cpe_archivos` (migración 0049, solo tablas nuevas): la misma empresa
  en dos estudios se baja una sola vez. Un estudio ve los comprobantes de su RUC solo si su Clave SOL está validada.
- **Lista:** sale del SIRE y de las LC ya leídos (facturas, boletas, LC y notas). Las LC van como emitidas por la
  empresa, en compras. Boletas de venta y sus notas quedan **a pedido**.
- **Descarga:** datos completos (con ítems), PDF y XML; el CDR se saca del ZIP del XML (ahorra una llamada) y si
  no viene se pide aparte. Archivos en `cpe/{ruc}/{periodo}/...zip` con huella SHA-256, en el disco hoy y en R2
  cuando se active (mismo módulo de almacenamiento).
- **Errores de SUNAT clasificados:** 500 se reintenta hasta 8 veces; 422 código 113 = **no existe** (p. ej. el CDR
  de lo emitido en el portal); 422 código 112 = **antiguo** (solo sale por pedido, Fase 4); token vencido = se
  renueva. Si dos comprobantes de un mismo emisor fallan del todo, lo demás de ese emisor espera a la próxima
  vuelta; si una vuelta no resuelve nada, se detiene hasta la próxima madrugada.
- **Trabajos:** cola nueva `comprobantes` que los workers atienden **después** de la de consultas (los robots
  siempre pasan primero). Una sola cadena de vueltas de 10 minutos. Cada madrugada a las 3:30 a.m. (8:30 UTC) se
  actualiza la lista de los RUC con clave validada y SIRE de los **últimos 2 meses** y se arranca la cadena.
- **A pedido:** `POST /empresas/{id}/comprobantes/{comprobante}/descargar` baja en el momento (también boletas).
  Además `GET /empresas/{id}/comprobantes?periodo=` (lista), el detalle y `.../archivos/{pdf|xml|cdr}` (ZIP).
  La pantalla es la Fase 3.

**Prueba real** (base temporal en memoria, sin tocar la de producción):

| Empresa | Comprobantes | Completos | Notas |
|---|---|---|---|
| MISKY (oct-nov 2026) | 69 (58 procesados en 13 min) | 55: datos, PDF, XML y CDR si existe | Ventas, compras y notas de crédito (F7). 14 CDR "no existe" (series E001 del portal: normal). 11 quedaron para la siguiente vuelta porque su emisor (series FN..) falló dos veces |
| KHASP (feb y nov 2026) | 15 | 11: las 10 LC y la factura de venta (sin CDR: las emite el portal) | Las 4 compras de series FV11/FV20 (un emisor grande) dan 500 **siempre** como recibidas: falla de SUNAT con ese emisor; 2 se intentaron y 2 quedaron para después |

**Medido:** ~60 % de las llamadas devuelven el 500 al azar; con los reintentos cada comprobante toma ~14 s.
Unos 12 KB por comprobante completo. Para ~11.000 comprobantes al mes (sin boletas) son ~1,5 h diarias de un
worker, con prioridad baja. La primera vuelta (2 meses de toda la cartera) tardará unos días.

Pendiente para las fases siguientes:
- Fase 3: la pantalla (lista, detalle con ítems, descargas y ZIP del mes).
- Fase 4: pedidos masivos para lo "antiguo" y para los emisores que siempre fallan (el formato del pedido ya
  está leído del código de la página: `POST /comprobantes/{ruc}/pedidos`); historia de 12 meses.
- La consulta con filtros (`/comprobantes/{ruc}-{tipo}-{filtro}?numSerieCpe&fecEmisionIni...`) podría dar la
  lista sin depender del SIRE: falta probarla con todos sus parámetros.

### Estado de la Fase 3 (05/12/2026)

Pantalla **Comprobantes de pago** (`/empresas/{id}/comprobantes`), con el estilo de "Compras del año":

- **Entradas:** botón "Comprobantes de pago" en la cabecera de la empresa y en el tablero de Liquidación en vivo
  (caja de Compras, abre el mes del tablero).
- **Lista del mes** (13 meses; por defecto el mes anterior): Todos / Ventas / Compras, filtro por tipo, por estado
  (con archivos, por bajar, boletas a pedido, no están en SUNAT), búsqueda por nombre, RUC o número y CSV.
  Cada fila muestra PDF, XML y CDR: en verde los ya bajados (clic: el PDF se abre en otra pestaña, el XML y el CDR
  se bajan sueltos, sacados del ZIP de SUNAT con `?suelto=true`). Los anulados o de baja llevan su etiqueta.
- **Detalle** (panel lateral): emisor, receptor, ítems, totales (OSE o portal, normalizados en
  `cpe.detalle_de`), relacionados, observación y "Bajar ahora de SUNAT" para boletas a pedido y lo que falló.
- **Bajar lo que falta:** `POST .../comprobantes/bajar?periodo=` completa la lista, reintenta lo que quedó en
  error aunque haya agotado sus intentos y arranca la cadena; la página se actualiza sola mientras baja.
- **ZIP del mes:** `GET .../comprobantes/zip?periodo=&libro=` arma (en un archivo temporal) `Ventas/` y
  `Compras/` con el PDF, XML y CDR de lo ya bajado, sin repetir el CDR que viene dentro del XML, y un
  `resumen.csv` con el estado de cada comprobante.
- **Visibilidad por RUC compartido:** todo pasa por la misma regla de la Fase 0: el estudio ve los comprobantes
  de su RUC solo si su propia Clave SOL entró bien, aunque los haya bajado la clave de otro estudio; si no, la
  pantalla explica por qué y lleva a la configuración de la empresa.

### Avance de la Fase 4 (07/12/2026)

- **Respaldo con la consulta anterior** (b120a2b, desplegado): lo que la API no entrega (BCP) sale como "Reporte"
  de la consulta 11.9.5.1.1, sin validez tributaria. Probado con 3 facturas BCP de MISKY.
- **Boletas de venta por tamaño:** conteo del 07/12 en las 50 empresas con Liquidación en vivo: 12.695 boletas
  de venta desde 12/2025 en 14 RUC (6 con más de 100 al mes) y **ninguna boleta de compra** en el SIRE. Un mes
  con hasta 50 boletas se baja una por una de noche; con más, por **pedido masivo** (un ZIP con todos los XML).
  Probado con ZONA SPORT 11/2026: SUNAT lo procesó en segundos, 120 XML = 120 boletas del SIRE, totales iguales.
  El PDF de esas boletas queda a pedido; sus datos (ítems, totales) se leen del XML (`app/cpe_xml.py`).
  SUNAT da pedidos masivos de los últimos 6 meses.
- **Menos trabajo repetido:** "Bajar lo que falta" pone su RUC primero en la cadena; un emisor que la API nunca
  responde queda marcado 24 h (solo si la API sí respondió a otros); lo bajado en sus primeros 10 días se revisa
  una vez por si se dio de baja; una Clave SOL rechazada por SUNAT no la prueban los robots programados por 7 días
  o hasta que se cambie (migración 0050).
- **Descargar, avance y reporte en PDF (07/12/2026):** los botones pasan a "Traer de SUNAT" (pedir lo que falta)
  y "Descargar" (guardar en la PC), que abre una ventana: mes o año completo, ventas/compras, y solo PDF, PDF y
  XML, PDF+XML+CDR o solo el resumen para Excel. El ZIP del año se arma en segundo plano (cola "comprobantes",
  adelante) en `sunat_data/exportaciones/` y se guarda 24 h. Encima de la lista, una barra con el avance del mes
  y sus etapas (lista del SIRE, uno por uno, pedido masivo, lo que SUNAT no entrega). El reporte de la consulta
  anterior se guarda en PDF (Chromium de la imagen, `app/html_pdf.py`, ~1 s); los HTML de antes se convierten
  solos en la cadena de descargas.
- **Cualquier periodo en Descargar (07/12/2026):** la ventana deja elegir un mes cualquiera (al momento), varios
  meses desde-hasta (hasta 24, una carpeta por mes) o un año, sin cambiar el mes de la pantalla. Varios meses y
  el año se arman en segundo plano con `armar_zip_periodos` (`armar_zip_anual` queda para trabajos ya encolados);
  `/resumen` y `POST /zip-anual` aceptan `desde`/`hasta`. Cualquier combinación de PDF, XML y CDR.
- **Panel en vivo, descarga masiva y aviso global (07/12/2026):** el panel del módulo muestra por empresa qué hace
  el robot ahora (`actividad`: trabajando / en cola / pausa, con la clave Redis `cpe:trabajando` que pone la
  cadena), el mes queda fijo arriba al bajar por la lista y se actualiza solo (15 s si hay movimiento). "Descarga
  masiva" arma en segundo plano un ZIP con lo ya traído de todas las empresas del panel con clave validada, una
  carpeta por empresa (`armar_zip_masivo`, `/comprobantes/zip-masivo`, estado por usuario 24 h). Los ZIP en segundo
  plano se siguen desde `TrabajosContext`: salen en "trabajos en curso" del menú y, al terminar, un aviso abajo a la
  derecha con el botón para descargarlo, en cualquier pantalla. La barra de avance de la empresa se pliega (clic
  para ver las etapas). La ventana Descargar pasó a `components/VentanaDescarga.js`.
- **"Traer de SUNAT" de todas las empresas (07/12/2026):** el botón principal del panel pide a SUNAT lo que
  falta de todas las empresas con clave validada, desde el mes elegido hasta hoy (`POST /comprobantes/traer`,
  trabajo `cpe.traer_de_sunat` adelante en la cola): completa la lista, reintenta lo que quedó en error, anota
  los pedidos masivos de boletas y arranca la cadena. El ZIP de todas queda como botón secundario "Descargar ZIP".
- **Comprobantes de baja o anulados en SUNAT (07/12/2026):** si `indEstadoCpe` (o el `ind_estado` de la consulta
  anterior) es "1" (baja) o "2" (anulado o revertido), el robot no baja su PDF, XML ni CDR: los archivos quedan
  en estado `anulado` (`cpe.es_anulado`, `_marcar_anulado`, también en la revisión de bajas). Los que ya se habían
  bajado antes de la baja no entran al ZIP (individual, de varios meses ni masivo) y la pantalla los muestra como
  "anulado" (`estado_a_mostrar`; el XML suelto responde 409). Solo el reporte de la consulta anterior se puede
  abrir, porque muestra el estado en SUNAT. El resumen CSV suma la columna "Estado SUNAT" (después de Total). En
  pantalla: situación "De baja o anulados" (filtro, tramo rojo de la barra, aviso en el detalle) y no cuentan
  para el porcentaje de avance; el panel los cuenta en `anulados` (columna Otros).
- **12 meses para toda la cartera (09/12/2026):** la meta de la Fase 4. Medido ese día con consultas de solo
  lectura: la API entrega bien comprobantes de hace 12 meses (lo más antiguo bajado es del 01/12/2025; un solo
  "antiguo", suelto), pero de las 50 empresas con Liquidación en vivo solo 10 tenían 11-12 meses del SIRE leídos;
  29 tenían 2 meses y 8 uno o ninguno. Faltaba el SIRE, de donde sale la lista. Dos cambios:
  - **Historia del SIRE** (`encolar_historia_sire`, cada tarde a las 6:00 p.m. de Lima, 23:00 UTC): a cada
    empresa (una por RUC, con API del SIRE y clave) se le lee el tramo más reciente de hasta 3 meses que le
    faltan de los 12 anteriores (`meses_sin_sire`: sin lectura del SIRE completada ni comprobantes guardados).
    Primero las que más meses deben, espaciadas 3 minutos por mes, hasta 170 minutos (~55 meses por tarde):
    termina antes del chequeo del buzón de las 02:15 UTC. Lo que no entra o falla va la tarde siguiente (a esa
    hora no hay reintentos automáticos). Con ~400 meses faltantes, la cartera completa tarda una semana.
  - **Comprobantes de 13 meses** (`MESES_HISTORIA`): la lista de la madrugada cubre el mes en curso y los 12
    anteriores. La cadena baja primero los últimos 2 meses de todos los RUC y después la historia, que no se
    baja en las horas de los robots (`VENTANAS_ROBOTS_UTC`: 02:00-05:00, 06:15-09:30 y 10:45-13:30 UTC); si la
    ventana la corta, la cadena se programa para cuando termine (sin bloquear un "Bajar lo que falta", que baja
    todo lo de su RUC a cualquier hora). Las boletas de meses de más de 6 meses con más de 50 al mes siguen a
    pedido (SUNAT da pedidos masivos solo de 6 meses).
- **Fecha de inicio de actividades (10/12/2026), para toda la aplicación:** la app no la guardaba y cada lectura
  usaba una fecha fija (deudas y declaraciones desde 2020, detracciones desde 2022, liquidación 12-13 meses, la
  historia del SIRE, "Compras del año" y guías desde 01/2026). Ahora `Empresa.fecha_inicio_actividades`
  (migración 0052, solo una columna) la llena el robot del buzón con la misma Ficha RUC que ya abre para el estado
  del contribuyente (`core_scraper/ficha_ruc_texto.py`; formato verificado en una Ficha RUC real:
  "Fecha de Inicio de Actividades 01/01/2021"), también para la misma empresa en otros estudios. Una sola regla
  (`app/inicio_actividades.py`): cada lectura empieza en el mes más reciente entre su inicio de siempre y el mes
  de inicio; sin la fecha, todo sigue igual que antes. Aplicada en deudas, declaraciones, carga inicial de
  detracciones, todas las fuentes de la Liquidación en vivo (`crear_lecturas`: una fuente cuyo rango queda entero
  antes del inicio no se crea), la historia del SIRE, "Compras del año" y guías. El cuadro de Declaración mensual
  toma la fecha de inicio como "obligada desde" cuando la empresa aún no tiene declaraciones (antes, "siempre").
  La ficha de la empresa muestra la fecha junto al RUC.
- **Reportes provisionales (10/12/2026):** un comprobante que quedaba solo con el reporte de la consulta anterior
  no se volvía a pedir nunca. En producción eran 1.516 (11 % de lo resuelto) y 1.391 ni siquiera se habían
  pedido a la API: iban directo al reporte por la marca de 24 h de su emisor. Ahora (migración 0053:
  `reintentar_en` y `reintentos_reporte`; los reportes que ya hay se vuelven a pedir desde el despliegue) se
  reintentan en la pasada de historia de la cadena con esperas de 1, 3, 7, 14 y 30 días y luego cada 30, mientras
  el comprobante no pase de 335 días (la API entrega 12 meses; "antiguo" termina). Si sale, queda "ok": PDF real
  (si SUNAT no lo da, sigue el reporte), XML y CDR por la cadena; el reporte queda como constancia en `datos`.
  **Regla por emisor:** 3 reintentos seguidos que fallan con la API respondiendo a otros dejan al emisor "sin
  archivos" por 7 días (Redis `cpe:sin_archivos:{emisor}`, el BCP): sus reportes no se piden uno por uno y lo
  nuevo va directo al reporte; vencida la marca se prueba uno solo y, si sale, vuelven todos. Con SUNAT entera
  sin responder no se culpa al emisor y se corta a los 10 fallos seguidos. La pantalla dice cuándo se vuelve a
  pedir, si el emisor está "sin archivos" o si ya es definitivo.
