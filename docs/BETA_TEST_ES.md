# Programa de pruebas beta — Repetier Fleet 0.3.0a1

¿Tienes una impresora 3D conectada a Repetier Server? Ayúdanos a verificar la compatibilidad de la versión piloto; **no hace falta iniciar una impresión para participar**.

## 1. Qué necesitamos antes de empezar

- Un equipo con Repetier Server y al menos una impresora ya configurada y conocida por su operador.
- La versión piloto de [la guía de instalación](MULTI_PRINTER_ES.md). Empieza con las herramientas de solo lectura.
- Anota fabricante/modelo, versión de firmware y de Repetier, sistema operativo (Windows/Linux/macOS), tipo de conexión y número de impresoras. No compartas nombres de red, credenciales, IPs, slugs, rutas o datos de clientes.

Tu hardware debe funcionar normalmente en el panel de Repetier antes de probar el asistente. Si no aparece allí, registra el bloqueo sin intentar configurar firmware, cambiar cableado o desactivar protecciones solamente por esta prueba.

## 2. Prueba común (10–15 minutos después de instalar)

| Prueba | Qué queremos confirmar | Resultado |
|---|---|---|
| A1 — Descubrimiento | Número de impresoras coincide con el panel de Repetier. | OK / Falló / No probado |
| A2 — Estado y capacidades | La impresora seleccionada coincide; temperatura, límites y estado reportados coinciden con su panel. Los campos ausentes se muestran como desconocidos. | OK / Falló / No probado |
| A3 — Cola de solo lectura | Ver la cola de la impresora correcta sin modificarla. | OK / Falló / No probado |
| A4 — Dos máquinas (si tienes) | Seleccionar cada slug y confirmar que sus datos no se mezclan; reportar error parcial correctamente si alguna está offline. No desconectes una máquina en actividad para provocar el caso. | OK / Falló / No probado |
| B1 — Laminado offline (opcional) | Con PrusaSlicer y un INI aprobado de esa máquina, laminado de un cubo sintético de 10 mm; revisar vista previa, material, boquilla y configuración del G-code. No enviarlo ni imprimirlo. | OK / Falló / No probado |
| C1 — Impresión supervisada (opcional posterior) | Solo después del piloto de lectura/laminado y si el operador decide hacerlo, usar un perfil y procedimiento previamente aprobados por la persona. Medir tiempo y resultado; no autoriza control automático. | OK / Falló / No probado |

No inventes un resultado para una prueba que no realizaste. Un OK de descubrimiento no demuestra compatibilidad de laminado ni de impresión. Si se cruzan datos/trabajos, aparecen comandos inesperados o temperaturas incorrectas, **detén el paso** y reporta el problema.

En Codex, ejemplos:

```text
$repetier-gcode Muestra mis impresoras y sus capacidades. Solo consulta.
$repetier-gcode Revisa el perfil aprobado de la impresora seleccionada y prepara un laminado sintético sin cargarlo a Repetier.
```

## 3. Reporte técnico opcional, sin datos privados

Desde el repositorio y el entorno Python instalado, ejecuta (en el mismo equipo donde tienes acceso a Repetier):

```text
python scripts/beta_report.py
```

El comando requiere `REPETIER_SERVER_URL` y, si Repetier requiere autenticación, la variable local `REPETIER_SERVER_APIKEY`; no solicita ni muestra claves. Si tu configuración del MCP inyecta esas variables solamente en Codex, configura el entorno del proceso local antes de esta prueba, sin pegar secretos en mensajes. Opcional: `--printer-slug <slug-exacto>` para una sola máquina. El comando no cambia colas, temperaturas, configuración ni inicia impresiones.

Genera un JSON local en pantalla: versión del MCP, familia del SO, número de impresoras y presencia/ausencia de campos. Omite direcciones, slugs, nombres, trabajos, identificadores, coordenadas, mediciones, registros completos y mensajes de error sin censurar. **Revisa el texto antes de compartirlo**; puedes mandar únicamente el formato manual si prefieres. El informe no sustituye las comprobaciones visuales de A2/A3, ni certifica que una impresora esté segura o calibrada.

## 4. Enviar retroalimentación

Tú eliges el canal:

1. **GitHub:** [Abrir un reporte BETA prellenado](https://github.com/Nstalej/repetier-mcp/issues/new?title=%5BBETA%5D%20Modelo%20-%20Firmware&body=**Modelo%20%2F%20fabricante%3A**%0A**Firmware%20y%20versi%C3%B3n%3A**%0A**Repetier%20Server%20versi%C3%B3n%3A**%0A**Sistema%20operativo%3A**%0A**MCP%20%2F%20skill%20versi%C3%B3n%20o%20commit%3A**%0A**Conexi%C3%B3n%20(USB%20%2F%20red%20%2F%20otro)%3A**%0A**N%C3%BAmero%20de%20impresoras%20probadas%3A**%0A%0A-%20Descubrimiento%3A%20OK%20%2F%20Fall%C3%B3%20%2F%20No%20probado%0A-%20Estado%20y%20capacidades%3A%20OK%20%2F%20Fall%C3%B3%20%2F%20No%20probado%0A-%20Cola%20de%20solo%20lectura%3A%20OK%20%2F%20Fall%C3%B3%20%2F%20No%20probado%0A-%20Laminado%20offline%3A%20OK%20%2F%20Fall%C3%B3%20%2F%20No%20probado%0A-%20Impresi%C3%B3n%20supervisada%20opcional%3A%20OK%20%2F%20Fall%C3%B3%20%2F%20No%20probado%0A%0A**Qu%C3%A9%20pas%C3%B3%20y%20pasos%20para%20reproducir%20(sin%20datos%20privados)%3A**%0A**JSON%20del%20beta_report%20revisado%20(opcional)%3A**%0A%0ANo%20adjuntes%20claves%2C%20IPs%2C%20slugs%20reales%2C%20rutas%2C%20perfiles%20privados%2C%20logs%20%C3%ADntegros%20o%20modelos%20de%20clientes.). Exige una cuenta de GitHub y el reporte será público. Revisa que no incluya información privada.
2. **Mensaje privado al coordinador del grupo:** copia el siguiente formulario y envíalo como texto. Adjunta el JSON revisado solo si quieres. No necesitas crear una cuenta de GitHub para este método.

```text
Modelo / fabricante:
Firmware y versión:
Repetier Server versión:
Sistema operativo:
MCP / skill versión o commit:
Conexión (USB / red / otro):
Cantidad de impresoras:
A1 descubrimiento: OK / Falló / No probado
A2 estado/capacidades: OK / Falló / No probado
A3 cola lectura: OK / Falló / No probado
A4 dos impresoras: OK / Falló / No probado
B1 laminado offline: OK / Falló / No probado
C1 impresión opcional: OK / Falló / No probado
Qué falló y cómo reproducir:
Versión de PrusaSlicer y material/nozzle (si probaste B1):
```

No compartas .gcode de clientes, perfiles completos, claves, IP, nombre del equipo, número de serie, logs completos, capturas del escritorio con datos sensibles ni datos de otra persona. Si detectas un problema de seguridad, reporta por privado al mantenedor, no publiques credenciales ni información de la red.

## 5. Matriz de compatibilidad y criterios para la versión estable

Objetivo inicial de reclutamiento: **5–10 voluntarios**, buscando al menos 5 modelos distintos y 3 combinaciones de familia de firmware/configuración de Repetier (p. ej. Marlin, Repetier y una instalación compatible de Klipper/RepRapFirmware), Windows y Linux, distintas geometrías y boquillas, y al menos un servidor con dos impresoras. No asumimos que cualquier modelo es compatible: la matriz refleja solo las configuraciones realmente probadas.

Ejemplo de registro (no representa resultados de usuarios nuevos):

| Modelo | Firmware | SO | Repetier | Monitor A1–A4 | Laminado B1 | Impresión C1 | Estado |
|---|---|---|---|---|---|---|---|
| Artillery Sidewinder X1 | Marlin | Windows | versión por corroborar | API de lectura A1/A2 comprobada, una máquina | prueba de cubo real con wrapper anterior X1; nueva genérica pendiente | no probado para esta versión | piloto parcial |
| Por registrar | — | — | — | No probado | No probado | No probado | pendiente |

Una versión estable candidata requiere: informes distinguibles por versión, resultados reproducibles, ningún cruce de identidad entre impresoras o arranque no solicitado, corrección y nueva prueba de bloqueos críticos, y documentación de los límites de cada modelo. La cobertura de lectura no equivale a la de control físico. Si no conseguimos diversidad suficiente, publicar como **beta** y no prometer universalidad; las pruebas simuladas complementan la experiencia real pero no la reemplazan.
