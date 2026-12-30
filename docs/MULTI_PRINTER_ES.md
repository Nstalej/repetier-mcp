# Repetier + Codex: centro de control para makers y granjas pequeñas

**Objetivo:** una conversación, varias impresoras, perfiles y trabajos separados. La skill es el procedimiento de trabajo; el MCP es el adaptador que consulta/actúa sobre Repetier Server. El laminador crea el G-code. Ninguna capa sustituye el firmware o los controles de seguridad físicos.

```text
Codex / skill repetier-gcode
  ├── Registro privado: impresora A + perfiles PLA/PETG
  ├── Registro privado: impresora B + perfiles y boquillas propios
  ├── PrusaSlicer: crea G-code para la impresora elegida
  └── MCP Repetier: consulta y gestiona por printer_slug
            └── Repetier Server local
                  ├── Impresora A
                  └── Impresora B
```

## 1. Conecta primero tus impresoras

Descarga el servidor desde los [binarios oficiales](https://github.com/repetier/Repetier-Server/releases), instala en tu computadora y agrega cada máquina siguiendo el asistente de Repetier. La [versión 2.0](https://www.repetier-server.com/the-end-of-repetier-server-development/) incluye sin coste las antiguas funciones de pago; el fabricante terminó su desarrollo activo. Por ello verifica compatibilidad y mantén el servicio en una red confiable, no abierto a Internet. No es software de impresión universal: solo las impresoras/controladores y protocolos compatibles con tu instalación de Repetier. Algunos equipos cerrados, de resina o con protocolos propietarios necesitan otro adaptador; este proyecto no implementa esos adaptadores.

La [guía de granjas de Repetier](https://www.repetier-server.com/knowledgebase/multiple-printers-printer-farm/) explica que el límite práctico es la capacidad del equipo, cámaras, puertos, almacenamiento y red. Un fallo del equipo servidor afecta a todas las máquinas conectadas. Empieza con dos, no con toda una granja.

Antes de instalar el MCP, confirma que Repetier distingue físicamente cada impresora, que muestra sus nombres separados y que sus conexiones son correctas. Cada impresora recibe un slug estable. El nombre visible puede ser parecido o incluso duplicado; no es un identificador seguro.

## 2. Instala el MCP y la skill

Requiere Git, Python 3.10+ y Codex ejecutándose en el equipo/red que puede llegar a Repetier. PrusaSlicer es necesario solamente para generar G-code.

Versión de prueba 0.3.0a1 del pull request #1:

```sh
git clone -b feat/repetier-gcode-skill https://github.com/Nstalej/repetier-mcp.git
cd repetier-mcp
python -m venv .venv
```

Activa el entorno virtual: Windows PowerShell ` .\.venv\Scripts\Activate.ps1 `, Linux/macOS `source .venv/bin/activate`. Si PowerShell no permite activar scripts, usa directamente `.venv\Scripts\python.exe` en vez de cambiar la seguridad del sistema.

```sh
python -m pip install -e .
python scripts/install_skill.py
```

El instalador escribe una carpeta nueva de skill en `~/.agents/skills/`; si tu cliente gestiona skills en otro directorio, usa `--skills-dir` para elegirlo. Si ya tienes la skill, no la sobrescribe. Conserva y respalda tu registro y archivos privados al actualizar. En Codex, si no aparece inmediatamente, abre una conversación nueva o recarga el cliente.

Para el registro, consulta también los [ejemplos de enrolamiento, laminado y planificación](../skills/repetier-gcode/references/fleet-setup.md). El registro se conserva fuera del repositorio, en el área local de configuración de Codex.

Guía oficial: [conectar un MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) y [crear/usar skills](https://learn.chatgpt.com/docs/build-skills).

## 3. Configura Codex (primero solo lectura)

En la configuración MCP local, añade una entrada nueva, sin borrar las existentes. Sustituye `command` por la ruta absoluta al Python del entorno virtual (Windows, usa separadores / o las barras escapadas que exige TOML). Si Repetier requiere una clave, guárdala en tu entorno local como `REPETIER_SERVER_APIKEY` mediante el mecanismo seguro de tu sistema y permite únicamente esa variable. No la pegues en GitHub, mensajes ni ejemplos.

```toml
[mcp_servers.repetier_fleet]
command = "/ruta/absoluta/repetier-mcp/.venv/bin/python"
args = ["-m", "repetier_mcp.server"]
env_vars = ["REPETIER_SERVER_APIKEY"]
enabled_tools = ["list_printers", "printer_status", "list_jobs", "fleet_status", "printer_capabilities"]
default_tools_approval_mode = "prompt"

[mcp_servers.repetier_fleet.env]
REPETIER_MODE = "server"
REPETIER_SERVER_URL = "http://localhost:3344"
```

No configures un slug por defecto para una granja. La opción legacy `REPETIER_PRINTER_SLUG` es útil para una instalación anterior de una sola máquina, no una autorización para seleccionar impresora en una flota ambigua. Un MCP corresponde a un servidor local; si administras dos servidores, configura dos entradas con nombres diferentes y un registro separado por servidor. No confundas localhost de la nube con localhost de tu PC.

Para una primera prueba, mantén la lista reducida a herramientas de lectura. En una configuración adicional, habilita solo los controles que entiendas y necesites, con aprobación explícita. El control de una máquina real nunca debe activarse por una simple detección de impresora.

### Habilitar envío e impresión para la beta

Una vez superadas las consultas y terminado el laminado revisado, conserva el mismo servidor MCP y **amplía únicamente** su lista `enabled_tools` para el piloto supervisado:

```toml
enabled_tools = ["list_printers", "printer_status", "list_jobs", "fleet_status", "printer_capabilities", "queue_gcode", "start_job"]
default_tools_approval_mode = "prompt"
```

Estas dos líneas sustituyen las líneas correspondientes de la entrada `[mcp_servers.repetier_fleet]` anterior, no se pegan como una segunda configuración. Recarga el cliente y verifica las herramientas expuestas. El operador debe tener acceso al panel de Repetier y sus controles físicos. No habilites control crudo de G-code, arranques en lote ni permisos automáticos para esta prueba. Encolar no es arrancar: primero autoriza la carga, relee la cola y confirma por separado el inicio del ID/nombre exactos con la máquina físicamente preparada y la persona presente. La [prueba C1–C4](BETA_TEST_ES.md#2-casos-de-prueba) exige comprobar una impresión real; vuelve a modo lectura si finalizas el piloto o no puedes verificar las condiciones.

## 4. Prueba desde Codex sin imprimir

- `$repetier-gcode Muestra todas mis impresoras, separa conectadas y desconectadas, y dime qué trabajos tienen. No cambies nada.`
- `$repetier-gcode Registra la impresora que seleccioné con su firmware, límites, boquilla y perfil local aprobado de PLA. No copies el perfil de otra máquina.`
- `$repetier-gcode Prepara el G-code para este STL en la impresora seleccionada usando su perfil; no subas ni inicies la impresión.`
- `$repetier-gcode Revisa estas tres solicitudes y propone una distribución compatible de trabajos. Solo un plan, sin enviar nada a la cola.`

La memoria de impresión corresponde al registro privado, no a una clave ni a una conversación indefinida. Actualiza el registro cuando cambie la máquina, el extrusor, la boquilla, el firmware o el material. El perfil que produce G-code debe ser un perfil exportado y aprobado para ese equipo/laminador; las capacidades reportadas por el servidor son indicios, no sustituyen el perfil. No transfieras un G-code de otra máquina solo porque tenga el mismo material o nombre.

## 5. Flujo recomendado para una granja

1. Recibe un STL y requisitos de tamaño, acabado, material, cantidad, boquilla y fecha.
2. Compara máquinas compatibles, perfil, tiempo estimado y cola real; si faltan datos, marca "por verificar".
3. Genera un G-code por combinación de máquina/perfil; valida y revisa la vista previa, conserva huella digital y parámetros utilizados.
4. Solicita autorización para preparar la cola **sin arranque automático**. Revisa el identificador de trabajo, la impresora exacta y el resultado del servidor. No reintentes escrituras inciertas. El piloto se detiene si Repetier reporta arranque automático del siguiente trabajo habilitado o si no puede confirmar que está deshabilitado.
5. Para pausar, cancelar o reanudar, verifica también el nombre e identificador exactos del trabajo activo. Para arrancar, solicita confirmación específica del operador que tiene la máquina despejada, material correcto y presente; verifica el estado actual nuevamente. No programes el siguiente arranque automático.
6. Durante la ejecución consulta métricas y estado; al terminar compara tiempo estimado vs medido y registra la observación física del resultado. Haz diagnósticos de fallas en el contexto del fabricante del modelo concreto, no reutilices recetas de firmware de la X1.

El proyecto organiza solicitudes y ayuda al operador, pero no es un sistema de seguridad industrial ni un planificador autónomo de producción. Si los datos están desactualizados, el servidor falla o la máquina está offline, detén el paso afectado. No desactives las protecciones térmicas o de movimiento. Respeta derechos de uso de los modelos antes de vender impresiones.

## Validación

Las pruebas con impresoras simuladas son reproducibles y no necesitan acceso a hardware. La evidencia de un servidor real con una X1 no demuestra toda combinación de firmware y modelo ni autoriza control automático. Usa primero una consulta de solo lectura y un laminado sintético, y prueba otros modelos conforme a las capacidades publicadas de su fabricante. No incluyas en los informes públicos las URLs/archivos privados, nombres de clientes, modelos bajo licencia, credenciales ni logs originales.

## Participa en la beta

Si quieres ayudarnos a verificar otros modelos, sigue el [protocolo de pruebas y reporte seguro](BETA_TEST_ES.md). La impresión física enviada e iniciada mediante el agente es indispensable para declarar una configuración válida para impresión; si solo puedes probar lectura o laminado, aporta evidencia parcial sin asumir control compatible.
