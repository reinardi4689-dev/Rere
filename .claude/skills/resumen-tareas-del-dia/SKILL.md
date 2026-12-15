---
name: resumen-tareas-del-dia
description: Hace un resumen de todas las tareas programadas (scheduled tasks) que tocaban hoy, indica si cada una se ejecutó y si su resultado fue correcto (comprobando el correo o la salida que debía producir) y lo envía por Gmail. Úsala cuando el usuario pida "resumen de las tareas de hoy", "¿qué tareas han fallado?", "estado de las tareas programadas" o cuando la lance la tarea nocturna de las 22:00.
---

# Resumen diario de tareas programadas

Genera, en castellano, un parte de las tareas programadas del día con su resultado y
lo envía a **reinardi4689@gmail.com**. Funciona desatendida: no hagas preguntas,
decide con criterio y no inventes resultados (si algo no se puede comprobar, dilo).

## Paso 0 — Fecha y hora reales

```bash
TZ=Europe/Madrid date '+%Y-%m-%d %H:%M %Z'          # HOY y hora local
date -u +%Y-%m-%dT%H:%M:%SZ                           # AHORA_UTC
```

El "día" es desde las 00:00 hasta ahora, hora de Madrid (convierte a UTC para comparar:
CET = UTC+1 en invierno, CEST = UTC+2 en verano).

## Paso 1 — Listar las tareas

Carga con ToolSearch `mcp__claude-code-remote__list_triggers` (y `get_trigger` si hace falta).
Llama a `list_triggers` con `limit 100` y sigue `next_cursor` hasta que `has_more` sea false
(las páginas se cortan antes por tamaño: hay que paginar siempre). No uses
`include_completed` salvo para ver puntuales de hoy ya disparadas (pásalo a true en una
segunda pasada y quédate solo con las que tengan `run_once_at` hoy).

**Plan B** si `list_triggers` no está disponible (la rutina no tiene el conector
Claude_Code_Remote): saca la lista de tareas, horarios y estado del correo de hoy
«Organizador de agentes – <fecha>» (adjunto HTML; descárgalo con `download_gmail_attachment`)
y dilo en el informe.

**Excluye** esta misma tarea (la que se llama «Resumen diario de tareas programadas»).

## Paso 2 — ¿Cuáles tocaban hoy?

Para cada tarea:

- **Le tocaba hoy** si está `enabled` y su cron (en `CRON_TZ=Europe/Madrid`, o UTC si no lo
  indica) cae hoy antes de ahora, o si tiene `run_once_at` hoy. Interpreta el día de la
  semana / día del mes / mes del cron (p. ej. `* * 5` = viernes, `7-12 11 *` = 7-12 nov).
- **Se ejecutó hoy** si `last_run.fired_at` o `last_fired_at` es de hoy (hora de Madrid).
  Ojo: la hora real lleva unos minutos de retraso respecto al cron (jitter); no es un fallo.
- Las tareas **en pausa** o que no tocaban hoy no van en la tabla principal; solo se cuentan
  en una línea final ("N tareas no tocaban hoy, M en pausa").

## Paso 3 — ¿El resultado fue correcto?

Por cada tarea que tocaba hoy, decide el estado con estas fuentes, por orden:

1. **`last_run.status`** si viene en la respuesta: `ROUTINE_RUN_STATUS_SUCCEEDED` → la
   ejecución terminó; `FAILED` → ❌; `ABANDONED` → ❌ (abandonada); `PENDING`/`RUNNING` →
   ⏳ en curso. Una ejecución "SUCCEEDED" no garantiza que hiciera su trabajo: confirma con el punto 2.
2. **La salida esperada.** Lee el `prompt` de la tarea para saber qué debía producir
   (casi siempre un correo a reinardi4689@gmail.com con un asunto concreto; a veces una
   página de Notion, un archivo en Drive o un artifact). Búscalo:
   - Gmail (`mcp__Gmail__search_threads`, cárgalo con ToolSearch):
     `to:reinardi4689@gmail.com after:<AAAA/MM/DD de hoy> subject:"<parte fija del asunto>"`.
     Si el prompt exige adjunto (PDF, mp3, pptx, html), abre el hilo con `get_thread` y
     comprueba que el adjunto está.
   - Si además debía crear algo en Notion/Drive, una comprobación ligera basta (una búsqueda);
     no la hagas si no hay conector.
   - Correos de aviso de fallo que la propia tarea envía (p. ej. "no se pudo adjuntar")
     cuentan como ⚠️ parcial.
3. **Tareas que terminan en silencio si no hay novedades** (p. ej. Post factum, La Civiltà
   Cattolica, episodios de podcast, boletines que no salen en fin de semana): si se ejecutó y
   no hay correo, márcalas ⚪ «Sin novedades (no había contenido nuevo)» solo si su prompt
   dice que en ese caso no envía nada. Si puedes comprobar rápidamente que sí había contenido
   nuevo (p. ej. un boletín de hoy en la bandeja de entrada sin su resumen enviado), entonces es ❌.

Estados posibles (usa exactamente estos):

| Icono | Estado | Cuándo |
|---|---|---|
| ✅ | Correcto | Se ejecutó y está la salida esperada (con adjunto si lo exigía) |
| ⚪ | Sin novedades | Se ejecutó, no había nada que hacer y su prompt prevé terminar sin enviar |
| ⚠️ | Parcial | Salida incompleta: falta adjunto, falta Notion/Drive, correo de aviso |
| ❌ | Fallida | `FAILED`/`ABANDONED`, o se ejecutó y falta la salida que debía producir |
| ⛔ | No se ejecutó | Le tocaba hoy y no hay ejecución de hoy |
| ⏳ | En curso | Sigue ejecutándose |
| ❔ | No verificable | No hay forma de comprobar el resultado (explica por qué) |

## Paso 4 — Redactar el resumen

Formato (HTML sencillo para el correo, Georgia/sans-serif, ancho máx. 680 px):

1. Título: «Tareas programadas – <fecha larga en castellano>».
2. Una línea de balance: «X tareas hoy: A correctas, B sin novedades, C con problemas».
3. Tabla ordenada por hora: Hora (Madrid) · Tarea · Estado (icono + texto) · Detalle
   (asunto del correo encontrado, o qué falta / motivo del fallo, en una frase).
4. Sección «Qué revisar» solo si hay ⚠️ ❌ ⛔ ❔: una viñeta por tarea con la acción sugerida.
5. Línea final con las tareas que no tocaban hoy y las que están en pausa (nombres).

Escapa el texto con `html.escape` si lo generas con un script. Nada de datos inventados.

## Paso 5 — Enviar y avisar

- Envía con `mcp__Gmail__send_message` (cárgalo con ToolSearch) a `["reinardi4689@gmail.com"]`,
  asunto «Resumen de tareas programadas – <D mmm AAAA>», `htmlBody` con el informe y `body`
  con una versión corta en texto plano. Antes de reintentar un envío fallido, busca en
  Enviados ese asunto para no duplicar.
- Si hay problemas (⚠️ ❌ ⛔), manda además una `PushNotification` (cárgala con ToolSearch)
  con una línea: «N tareas con problemas hoy: <nombres>». Si todo fue bien, no hace falta.
- Termina con 1-2 líneas: balance del día y confirmación del envío del correo.

Si se invoca a mano en una conversación (no desde la tarea nocturna), muestra el resumen
en el chat y pregunta antes de enviar el correo.
