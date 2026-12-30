# Programa de pruebas beta — Repetier Fleet 0.3.0a1

La beta comprueba el flujo que realmente necesita un maker: **pedir una impresión al agente, preparar un G-code compatible, enviarlo a la impresora correcta, iniciar con autorización, monitorear y verificar la pieza física**. Una consulta de estado no certifica que se pueda imprimir.

Puedes aportar un resultado parcial si alguna etapa falla o tu hardware no permite avanzar con seguridad. La impresión física C1–C4 es **necesaria para declarar que una configuración imprime mediante el agente**; la generación B1 es necesaria para declarar el flujo completo desde STL.

## 1. Requisitos y modelo común

- Instala [la versión piloto](MULTI_PRINTER_ES.md). Primero comprueba que Repetier reconoce y controla normalmente la máquina. Usa un equipo FFF con perfil local de material y boquilla ya aprobado. Otros equipos pueden aportar lectura o un G-code propio validado; no prometemos generación universal.
- Usa el [cubo sintético de 20 × 20 × 20 mm](../examples/beta/cube-20mm.stl) (STL sin unidades: importar en mm). Es geometría, **no** G-code listo para compartir entre impresoras. Puedes usar otro STL de prueba propio, indicando cuál y sus dimensiones; no uses piezas de clientes.
- Registra el modelo, firmware, versión de Repetier, SO, cliente de IA/MCP y commit. Mantén el perfil conocido de tu impresora y registra material, boquilla, altura de capa y relleno; no impongas temperaturas universales. La idea es probar el flujo, no recalibrar ni modificar firmware.
- Para la impresión, operador presente durante el trabajo, máquina mantenida y despejada, material correcto, cama libre, protecciones normales, y sin otros trabajos activos en la máquina elegida. Si Repetier no confirma que el arranque automático del siguiente trabajo está deshabilitado, el piloto bloquea cola/inicio. No eludas el bloqueo.

## 2. Casos de prueba

Registra cada caso como OK, Falló, Bloqueado, No probado o No aplica (justificado). Hazlos en orden. Un resultado negativo también cuenta como evidencia de la beta.

| Caso | Qué debe pasar |
|---|---|
| A1 Descubrimiento | La cantidad e identidad de las impresoras coinciden con Repetier. |
| A2 Estado y capacidades | La máquina elegida coincide; temperaturas, límites/estado coinciden con el panel; campos ausentes son desconocidos. |
| A3 Cola de lectura | Se ve solo la cola de la máquina seleccionada; ninguna modificación. |
| A4 Aislamiento (si hay 2+) | Consulta cada máquina y verifica que no se cruzan datos; si alguna ya está offline registra el error parcial. No desconectes equipos en actividad. |
| B1 Generación por skill | Registra el perfil aprobado y genera localmente el G-code del cubo con PrusaSlicer. Revisa vista previa, ubicación, perfil, boquilla/material y advertencias. No subas hasta aprobarlo. Si usas un G-code externo conocido para esa máquina, anota B1 no probado. |
| C1 Envío por MCP | Tras autorización específica, carga el archivo revisado en la cola de la máquina exacta; verifica ID/nombre en Repetier y que **no arranque** ni aparezca en otra cola. |
| C2 Arranque por MCP | Con la persona presente y tras nueva confirmación del trabajo exacto, el agente inicia ese mismo trabajo. Comprueba que efectivamente inicia en la máquina elegida, no solo que la API responde. |
| C3 Seguimiento | Verifica progreso y temperaturas reportadas comparándolos con el panel y el trabajo observado; registra inconsistencias, alarmas o pérdida de conexión. |
| C4 Resultado físico | Repetier registra finalización y el operador verifica la pieza; registra éxito de ejecución, calidad física, tiempo y defectos. No des por buena una impresión solo por marcar 100 %. |

Si C1 o C2 falla, no conviertas un arranque manual en éxito del agente. Registra el bloqueo; si se decide terminar manualmente, distingue ese resultado. Si hay cruce de impresoras, arranque inesperado, lecturas anómalas o pérdida de comunicación, detén la prueba y usa los controles locales de seguridad conforme al fabricante; no reintentes escrituras inciertas, ni desactives protecciones.

## 3. Cómo hacer la prueba con un agente

Completa A1–A4 en modo lectura, luego usa el perfil de tu máquina para B1. Ejemplos de solicitudes a Codex:

```text
$repetier-gcode Descubre mis impresoras y compara su estado con Repetier. Solo consulta.
$repetier-gcode Prepara el cubo de prueba de 20 mm en la impresora que seleccioné con mi perfil aprobado. Genera G-code local y muéstrame la revisión; no lo subas.
$repetier-gcode Encola este G-code revisado en la impresora acordada. No lo inicies. Verifica la cola y dime qué trabajo quedó listo.
$repetier-gcode Muéstrame el trabajo exacto pendiente y el estado actual para que yo confirme el inicio.
```

Para las últimas etapas, después de pasar la lectura, habilita **solo** las herramientas necesarias de impresión en [la configuración de prueba](MULTI_PRINTER_ES.md#habilitar-envío-e-impresión-para-la-beta). Usa el MCP para `queue_gcode(filepath, printer_slug)`, consulta `list_jobs(printer_slug)`, y luego `start_job(printer_slug, job_id, expected_name, confirmed=True)` únicamente después de la confirmación fresca de la persona y comprobación física indicada en la guía. El valor confirmed no reemplaza la autorización. Compara una segunda máquina si está disponible, sin interferir con trabajos activos. Durante la impresión, usa `printer_status` para consultar; si no puedes verificar finalización, indícalo.

En otro cliente de IA compatible con MCP, usa las herramientas equivalentes con ese mismo proceso; registra cliente y versión. Un agente externo que genera imágenes/modelos puede aportar un STL propio y revisado, pero una imagen por sí sola no es una pieza imprimible: revisa escala, malla y geometría antes de laminar. No ejecutes G-code externo no verificado. Este caso es una extensión optativa después del cubo común.

## 4. Evaluación de la pieza

- Registra tiempo estimado y real con el mismo criterio (con/sin calentamiento); no deduzcas tiempo real de campos inciertos. Gramos estimados y, si tienes báscula, gramos pesados de la pieza fría, indicando si incluyen soportes o restos.
- Comprueba primera capa, adherencia, dimensiones X/Y/Z después de enfriar si tienes calibrador, paredes, deformación, desplazamiento de capas, subextrusión y defectos superficiales. Describe el resultado: aceptable, defectuoso, no terminado o no evaluado. No hay una tolerancia universal.
- Una foto recortada de la pieza terminada aporta evidencia visual; es opcional por privacidad, no sustituye la descripción. Elimina metadatos/ubicación, caras, fondos identificables y etiquetas. Para una comparación adicional, repite la prueba con el mismo perfil y registra ambos resultados, o compara con un laminado/inicio manual ya conocido. Anota cambios entre corridas. No atribuyas un defecto al MCP sin comprobar causa.
- Separar siempre **transporte correcto**, **ejecución completada** y **calidad aceptable**. Un resultado defectuoso no equivale a aprobación integral.

## 5. Reporte técnico local (opcional)

```text
python scripts/beta_report.py
```

Usa el entorno Python instalado y la conexión local `REPETIER_SERVER_URL`, con `REPETIER_SERVER_APIKEY` local si es necesaria; no pegues claves en mensajes. Opcional `--printer-slug <slug-exacto>`. Este comando es solo lectura, no sube archivos ni controla impresoras; el JSON redactado contiene versión del MCP, SO, conteos y presencia de campos. Revisa antes de compartir. El resultado físico y C1–C4 se registran manualmente, **no** se infieren del JSON.

## 6. Entrega tu informe

[Abre el formulario BETA prellenado en GitHub](https://github.com/Nstalej/repetier-mcp/issues/new?title=%5BBETA%5D%20Modelo%20-%20Firmware%20-%20Impresi%C3%B3n&body=**Modelo%20%2F%20fabricante%3A**%0A**Firmware%20y%20versi%C3%B3n%3A**%0A**Repetier%20Server%20versi%C3%B3n%3A**%0A**SO%20y%20cliente%2Fagente%20(Codex%2C%20Claude%20u%20otro)%3A**%0A**MCP%20%2F%20skill%20versi%C3%B3n%20o%20commit%3A**%0A**Conexi%C3%B3n%20(USB%20%2F%20red%20%2F%20otro)%3A**%0A**N%C3%BAmero%20de%20impresoras%20probadas%3A**%0A**Laminador%20y%20versi%C3%B3n%20%2F%20origen%20del%20G-code%20(skill%2C%20externo%20aprobado)%3A**%0A**Material%20%2F%20boquilla%20mm%20%2F%20altura%20de%20capa%20mm%20%2F%20relleno%20%25%3A**%0A**Modelo%20de%20prueba%20(cubo%2020%20mm%20o%20equivalente%20documentado)%3A**%0A%0AMarca%20cada%20caso%20OK%20%2F%20Fall%C3%B3%20%2F%20Bloqueado%20%2F%20No%20probado%20%2F%20No%20aplica.%0A-%20A1%20descubrimiento%3A%0A-%20A2%20estado%20y%20capacidades%3A%0A-%20A3%20cola%20de%20lectura%3A%0A-%20A4%20aislamiento%20de%20dos%20impresoras%20(si%20hay%20dos)%3A%0A-%20B1%20generaci%C3%B3n%2Fvalidaci%C3%B3n%20G-code%20con%20la%20skill%3A%0A-%20C1%20carga%20por%20MCP%20sin%20arranque%20y%20en%20impresora%20correcta%3A%0A-%20C2%20inicio%20por%20MCP%20tras%20confirmaci%C3%B3n%20del%20operador%3A%0A-%20C3%20monitoreo%20correcto%20del%20trabajo%20durante%20ejecuci%C3%B3n%3A%0A-%20C4%20finalizaci%C3%B3n%20y%20pieza%20f%C3%ADsica%20retirada%2Finspeccionada%3A%0A-%20%C2%BFOtra%20impresora%20inici%C3%B3%20o%20recibi%C3%B3%20el%20trabajo%3F%20No%20%2F%20S%C3%AD%20%2F%20No%20aplica%3A%0A-%20%C2%BFArranque%20no%20pedido%3F%20No%20%2F%20S%C3%AD%3A%0A-%20Tiempo%20estimado%20%2F%20tiempo%20medido%20(min%2C%20indica%20si%20incluye%20calentamiento)%3A%0A-%20Gramos%20estimados%20%2F%20gramos%20pesados%20(opcional)%3A%0A-%20Dimensiones%20X%2FY%2FZ%20mm%20(opcional%2C%20despu%C3%A9s%20de%20enfriar)%3A%0A-%20Primera%20capa%20%2F%20adherencia%20%2F%20acabado%20%2F%20defectos%20(describe)%3A%0A-%20Calidad%3A%20aceptable%20%2F%20defectuosa%20%2F%20no%20terminada%20%2F%20no%20evaluada%3A%0A-%20%C2%BFIntervenci%C3%B3n%20f%C3%ADsica%20o%20manual%20en%20Repetier%3F%20cu%C3%A1l%20y%20por%20qu%C3%A9%3A%0A-%20Resultado%20de%20repetici%C3%B3n%20(si%20se%20hizo)%3A%0A-%20Foto%20recortada%20de%20pieza%20(opcional%2C%20sin%20datos%20personales%20ni%20metadatos)%3A%0A-%20Problema%20y%20pasos%20reproducibles%20(sin%20datos%20privados)%3A%0A-%20JSON%20de%20beta_report%20revisado%20(opcional%2C%20solo%20lectura)%3A%0A%0ANo%20publiques%20claves%2C%20IPs%2C%20slugs%20reales%2C%20rutas%2C%20n%C3%BAmeros%20de%20serie%2C%20perfiles%20completos%2C%20logs%20originales%2C%20archivos%20de%20clientes%20ni%20fotos%20con%20datos%20privados.) (cuenta de GitHub; publicación pública) o descarga/copia [el formulario de reporte](BETA_REPORT_TEMPLATE_ES.md) y envíalo por privado al coordinador del grupo. Incluye la información de todas las etapas, aunque no puedas completarlas. No hace falta publicar un perfil completo ni archivos de impresión. Si detectas problemas de seguridad, comunícalos en privado al mantenedor, sin claves ni detalles de tu red.

## 7. Matriz de compatibilidad y criterios de publicación

Meta inicial: 5–10 voluntarios, al menos cinco modelos y tres combinaciones de familia de firmware/configuración de Repetier, Windows y Linux; al menos un servidor con dos máquinas. No son resultados obtenidos todavía. Distingue versiones de agente/MCP/skill, perfil, impresora, firmware y material; no sumes campos desconocidos como éxitos.

| Modelo | Firmware / SO | A lectura | B generación | C1 envío | C2 inicio | C3 monitor | C4 terminación | Calidad | Estado |
|---|---|---|---|---|---|---|---|---|---|
| Artillery Sidewinder X1 | Marlin / Windows | lectura parcial comprobada en una máquina | cubo anterior X1 verificado; genérico pendiente | pendiente | pendiente | pendiente para beta | pendiente | no evaluada | piloto parcial |
| Por registrar | — | — | — | — | — | — | — | — | pendiente |

En los resúmenes separa el número de intentos de C2 realmente iniciados, impresiones terminadas y piezas aceptables; calcula tasas con esos denominadores explícitos y no cuentes bloqueos como impresiones iniciadas. Conserva los bloqueos y casos no probados en columnas separadas.

Para publicar como **impresión validada** en una configuración concreta: deben pasar A1–A3, C1–C4, sin arranque imprevisto, y la pieza debe ser aceptable; A4 es obligatorio para afirmar soporte multiimpresora probado. Para afirmar flujo completo STL → pieza se exige también B1. Recomendada una segunda ejecución por configuración para repetibilidad. Un ensayo con G-code externo solo valida transporte/ejecución, no generación por la skill. Bloqueos críticos requieren corrección y nueva prueba; modelos no probados se mantienen como tales. Si no se consigue evidencia de varios modelos, la publicación sigue como beta. Las pruebas simuladas no sustituyen las impresiones físicas.
