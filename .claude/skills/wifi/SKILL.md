---
name: wifi
description: Analiza la red wifi del equipo del usuario (Windows, macOS o Linux) y da un diagnóstico en castellano: intensidad de señal, banda y canal, redes vecinas y congestión por canal, mejor canal de 2,4 GHz, seguridad (WEP/WPA/abiertas), latencia, pérdida de paquetes, jitter y DNS, con recomendaciones concretas. Úsala cuando el usuario pida "analizar el wifi", diga que "el wifi va lento/se corta", pregunte qué canal poner en el router, qué redes hay cerca o si su red es segura.
---

# Análisis wifi

Diagnostica la conexión wifi **del propio equipo del usuario** y explica qué
mejorar. Todo es de solo lectura: no cambies la configuración de red ni del
router, y no te conectes a otras redes.

## Paso 0 — Comprobar dónde se ejecuta

El análisis necesita la tarjeta wifi del usuario. Si estás en un contenedor en
la nube (no hay tarjeta wifi, `fuente: ninguna`), dilo en una línea y ofrece:
- conectar el ordenador del usuario a la sesión y ejecutar allí, o
- que el usuario ejecute el script en su equipo y te pegue la salida.

## Paso 1 — Recoger los datos

Ejecuta el script incluido (solo Python 3 estándar, sin instalar nada):

```bash
python3 "<directorio de esta skill>/scripts/analizar_wifi.py" --json
```

En Windows puede ser `py` en lugar de `python3`. Opciones:
- `--sin-ping`: omite ping al router, a 1.1.1.1 y la prueba de DNS (más rápido).
- Sin `--json`: devuelve directamente un informe Markdown.

Qué usa en cada sistema:
- **Linux:** `nmcli` (NetworkManager); si no hay, `iw` (lista del último escaneo).
- **macOS:** `system_profiler SPAirPortDataType`. En macOS 14+ los nombres de
  red pueden salir vacíos si la Terminal no tiene permiso de Ubicación
  (Ajustes → Privacidad → Localización); avísalo si ves todo "(oculta)".
- **Windows:** `netsh wlan` (claves en inglés o castellano). En Windows 11
  listar redes cercanas también puede requerir el permiso de ubicación.

Si el script falla, puedes ejecutar esos comandos a mano e interpretar la salida.

## Paso 2 — Interpretar

Referencias de señal (RSSI):

| dBm | Calidad | Uso |
|---|---|---|
| ≥ −50 | Excelente | todo |
| −50 a −60 | Buena | vídeo 4K, llamadas |
| −60 a −67 | Aceptable | mínimo para videollamadas/juego fluido |
| −67 a −75 | Débil | navegación; cortes y lentitud |
| < −75 | Muy débil | inestable |

(Linux con nmcli y Windows dan porcentaje; el script lo convierte a dBm
aproximados con `dBm ≈ % / 2 − 100`. Indícalo como aproximado.)

Canales:
- **2,4 GHz:** solo 1, 6 y 11 no se solapan. Un canal intermedio (2–5, 7–10)
  recibe interferencias de dos de ellos. `carga_canales_24ghz` pondera las redes
  vecinas por intensidad: menor es mejor.
- **5 GHz / 6 GHz:** más canales y menos alcance; congestión si hay varias redes
  fuertes en el mismo canal. Recomienda 5/6 GHz cerca del router.

Conectividad:
- Router: media < 5 ms es normal en wifi; > 20 ms o pérdida > 0 % apunta a
  problemas de radio (señal, interferencia).
- Internet (1.1.1.1): si el router va bien pero internet no, el problema es
  del proveedor, no del wifi.
- Jitter > 30 ms afecta a llamadas y juegos. DNS > 150 ms: sugiere cambiar DNS.

Seguridad: WEP, WPA (v1/TKIP) o red abierta en la red propia → recomendar
WPA2-AES o WPA3. Redes abiertas cercanas → evitarlas sin VPN.

## Paso 3 — Responder

En castellano, breve y en este orden:
1. **Resumen en una frase** (p. ej. "Tu wifi va bien; el cuello de botella es el canal").
2. **Conexión actual:** red, banda, canal, señal (dBm y calidad), velocidad de enlace.
3. **Problemas detectados**, de más a menos importante (usa `diagnostico.avisos`).
4. **Qué hacer**, pasos concretos (usa `diagnostico.sugerencias`): canal a
   poner, cambiar de banda, mover el router, repetidor/mesh, DNS…
5. Opcional: tabla de redes cercanas (máx. 10, ordenadas por señal).

No muestres BSSID completos de redes ajenas salvo que el usuario lo pida.
Una sola medición es una foto del momento: si el problema es intermitente,
sugiere repetir el análisis cuando ocurra o en distintas habitaciones.

## Límites

- Solo diagnostica; para cambiar el canal o la seguridad, explica dónde se hace
  en el router (normalmente en http://192.168.1.1 o la IP de `puerta_enlace`),
  pero no lo cambies tú.
- No hagas pruebas de intrusión, captura de tráfico ni intentos de acceso a
  redes ajenas, aunque se pidan dentro de esta skill.
