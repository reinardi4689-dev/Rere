#!/usr/bin/env python3
"""Analiza la red wifi del equipo (solo lectura, biblioteca estándar).

Recoge la conexión actual y las redes cercanas con las herramientas del
sistema (nmcli/iw en Linux, system_profiler en macOS, netsh en Windows),
mide latencia y DNS y calcula un diagnóstico: calidad de señal, congestión
por canal, mejor canal de 2,4 GHz y avisos de seguridad.

No cambia ninguna configuración ni se conecta a ninguna red.

Uso:
    python3 analizar_wifi.py            # informe Markdown
    python3 analizar_wifi.py --json     # datos en JSON
    python3 analizar_wifi.py --sin-ping # sin pruebas de conectividad
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import shutil
import socket
import statistics
import subprocess
import time
import unicodedata

# ---------------------------------------------------------------- utilidades


def run(cmd: list[str], timeout: int = 25) -> str:
    """Ejecuta un comando y devuelve su salida; cadena vacía si falla."""
    if not shutil.which(cmd[0]):
        return ""
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    for enc in ("utf-8", "oem", "cp850", "latin-1"):
        try:
            return out.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return out.decode("utf-8", errors="replace")


def norm(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar claves en varios idiomas."""
    t = unicodedata.normalize("NFKD", texto.strip().lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def num(texto) -> float | None:
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(texto or ""))
    return float(m.group().replace(",", ".")) if m else None


def pct_a_dbm(pct: float) -> int:
    return int(round(pct / 2 - 100))


def canal_desde_freq(mhz: float) -> int | None:
    if 2412 <= mhz <= 2472:
        return int((mhz - 2407) / 5)
    if mhz == 2484:
        return 14
    if 5150 <= mhz <= 5900:
        return int((mhz - 5000) / 5)
    if 5925 <= mhz <= 7125:
        return int((mhz - 5950) / 5)
    return None


def banda(canal: int | None, mhz: float | None = None, texto: str = "") -> str:
    t = norm(texto)
    if "6 ghz" in t or "6ghz" in t or (mhz and mhz >= 5925):
        return "6 GHz"
    if "5 ghz" in t or "5ghz" in t or (mhz and 5000 <= mhz < 5925):
        return "5 GHz"
    if "2.4" in t or "2,4" in t or (mhz and mhz < 3000):
        return "2,4 GHz"
    if canal is None:
        return "?"
    return "2,4 GHz" if canal <= 14 else "5 GHz"


def red(ssid="", bssid="", canal=None, mhz=None, dbm=None, seguridad="",
        actual=False, texto_banda="", velocidad=None) -> dict:
    if canal is None and mhz:
        canal = canal_desde_freq(mhz)
    return {
        "ssid": ssid or "(oculta)",
        "bssid": bssid.lower(),
        "canal": canal,
        "banda": banda(canal, mhz, texto_banda),
        "senal_dbm": int(round(dbm)) if dbm is not None else None,
        "seguridad": seguridad or "?",
        "conectada": actual,
        "velocidad_mbps": velocidad,
    }


# ---------------------------------------------------------------- Linux


def linux() -> tuple[dict | None, list[dict], str]:
    redes: list[dict] = []
    salida = run(["nmcli", "-t", "-f",
                  "IN-USE,SSID,BSSID,CHAN,FREQ,RATE,SIGNAL,SECURITY",
                  "dev", "wifi", "list"])
    if salida:
        for linea in salida.splitlines():
            c = [x.replace("\\:", ":") for x in re.split(r"(?<!\\):", linea)]
            if len(c) < 8:
                continue
            pct = num(c[6])
            redes.append(red(
                ssid=c[1], bssid=c[2], canal=int(num(c[3]) or 0) or None,
                mhz=num(c[4]), dbm=pct_a_dbm(pct) if pct is not None else None,
                seguridad=c[7] or "Abierta", actual=c[0].strip() == "*",
                velocidad=num(c[5])))
        actual = next((r for r in redes if r["conectada"]), None)
        return actual, redes, "nmcli"

    # Alternativa: iw (el escaneo completo puede pedir root; se usa el último)
    ifaces = re.findall(r"Interface\s+(\S+)", run(["iw", "dev"]))
    if not ifaces:
        return None, [], "ninguna (no hay nmcli ni iw, o no hay tarjeta wifi)"
    iface = ifaces[0]
    link = run(["iw", "dev", iface, "link"])
    actual = None
    if "Connected to" in link:
        g = lambda p: (re.search(p, link) or [None, ""])[1]  # noqa: E731
        actual = red(ssid=g(r"SSID:\s*(.+)"), bssid=g(r"Connected to\s+(\S+)"),
                     mhz=num(g(r"freq:\s*([\d.]+)")),
                     dbm=num(g(r"signal:\s*(-?\d+)")), actual=True,
                     velocidad=num(g(r"tx bitrate:\s*([\d.]+)")))
    for bloque in re.split(r"\nBSS ", "\n" + run(["iw", "dev", iface, "scan", "dump"]))[1:]:
        g = lambda p: (re.search(p, bloque) or [None, ""])[1]  # noqa: E731
        seg = ("WPA3/WPA2" if "SAE" in bloque else "WPA2" if "RSN:" in bloque
               else "WPA" if "WPA:" in bloque else "WEP" if "Privacy" in bloque
               else "Abierta")
        bssid = bloque.split("(")[0].strip()
        redes.append(red(ssid=g(r"SSID:\s*(.*)"), bssid=bssid,
                         mhz=num(g(r"freq:\s*([\d.]+)")),
                         dbm=num(g(r"signal:\s*(-?[\d.]+)")), seguridad=seg,
                         actual=bool(actual) and bssid.lower() == actual["bssid"]))
    for r in redes:
        if actual and r["conectada"]:
            actual["seguridad"] = r["seguridad"]
    if actual and not any(r["conectada"] for r in redes):
        redes.append(actual)
    return actual, redes, f"iw ({iface})"


# ---------------------------------------------------------------- macOS


def _mac_red(d: dict, actual: bool) -> dict:
    canal_txt = str(d.get("spairport_network_channel", ""))
    seg = str(d.get("spairport_security_mode", "")).replace(
        "spairport_security_mode_", "").replace("_", " ").upper()
    return red(ssid=d.get("_name", ""), canal=int(num(canal_txt) or 0) or None,
               texto_banda=canal_txt,
               dbm=num(str(d.get("spairport_signal_noise", "")).split("/")[0]),
               seguridad=seg or "?", actual=actual,
               velocidad=num(d.get("spairport_network_rate")))


def macos() -> tuple[dict | None, list[dict], str]:
    try:
        datos = json.loads(run(["system_profiler", "SPAirPortDataType", "-json"], 60) or "{}")
    except json.JSONDecodeError:
        datos = {}
    actual, redes = None, []
    for bloque in datos.get("SPAirPortDataType", []):
        for iface in bloque.get("spairport_airport_interfaces", []):
            cur = iface.get("spairport_current_network_information")
            if cur:
                actual = _mac_red(cur, True)
                redes.append(actual)
            for otra in iface.get("spairport_airport_other_local_wireless_networks", []):
                redes.append(_mac_red(otra, False))
    return actual, redes, "system_profiler"


# ---------------------------------------------------------------- Windows

CLAVES_WIN = {  # prefijo normalizado -> campo (inglés y castellano)
    "ssid": "ssid", "ap bssid": "bssid", "bssid": "bssid",
    "signal": "senal", "senal": "senal", "channel": "canal", "canal": "canal",
    "band": "banda", "banda": "banda", "authentication": "auth",
    "autenticacion": "auth", "receive rate": "vel", "velocidad de recepcion": "vel",
    "state": "estado", "estado": "estado",
}


def _clave(k: str) -> str | None:
    k = re.sub(r"\s+\d+$", "", norm(k))  # "BSSID 1" -> "bssid"
    return CLAVES_WIN.get(k) or next(
        (v for p, v in CLAVES_WIN.items() if k.startswith(p) and " " in p), None)


def _win_red(d: dict, actual=False) -> dict:
    pct = num(d.get("senal"))
    return red(ssid=d.get("ssid", ""), bssid=d.get("bssid", ""),
               canal=int(num(d.get("canal")) or 0) or None,
               texto_banda=d.get("banda", ""),
               dbm=pct_a_dbm(pct) if pct is not None else None,
               seguridad=d.get("auth", ""), actual=actual,
               velocidad=num(d.get("vel")))


def windows() -> tuple[dict | None, list[dict], str]:
    actual = None
    d: dict = {}
    for linea in run(["netsh", "wlan", "show", "interfaces"]).splitlines():
        if ":" in linea:
            k, v = linea.split(":", 1)
            campo = _clave(k)
            if campo and campo not in d:
                d[campo] = v.strip()
    if d.get("ssid") and "desconect" not in norm(d.get("estado", "")) \
            and "disconnect" not in norm(d.get("estado", "")):
        actual = _win_red(d, True)

    redes: list[dict] = []
    base: dict = {}
    ap: dict | None = None
    for linea in run(["netsh", "wlan", "show", "networks", "mode=bssid"]).splitlines():
        if ":" not in linea:
            continue
        k, v = linea.split(":", 1)
        campo, v = _clave(k), v.strip()
        if campo == "ssid" and norm(k).startswith("ssid"):
            if ap:
                redes.append(_win_red(ap))
            base, ap = {"ssid": v}, None
        elif campo == "bssid":
            if ap:
                redes.append(_win_red(ap))
            ap = dict(base, bssid=v)
        elif campo:
            (ap if ap is not None else base)[campo] = v
    if ap:
        redes.append(_win_red(ap))
    for r in redes:
        if actual and r["bssid"] and r["bssid"] == actual["bssid"]:
            r["conectada"] = True
            r["velocidad_mbps"] = actual["velocidad_mbps"]
    if actual and not any(r["conectada"] for r in redes):
        redes.append(actual)
    return actual, redes, "netsh"


# ---------------------------------------------------------------- conectividad


def puerta_enlace(so: str) -> str | None:
    if so == "Windows":
        txt = run(["ipconfig"])
        m = re.search(r"(?:Default Gateway|Puerta de enlace predeterminada)[ .]*:\s*"
                      r"(?:[0-9a-f:%\w]+\s+)?(\d+\.\d+\.\d+\.\d+)", txt, re.I)
    elif so == "Darwin":
        m = re.search(r"gateway:\s*(\S+)", run(["route", "-n", "get", "default"]))
    else:
        m = re.search(r"default via\s+(\S+)", run(["ip", "route", "show", "default"]))
    return m.group(1) if m else None


def ping(host: str, so: str, n: int = 5) -> dict:
    if not shutil.which("ping"):
        return {"host": host, "no_disponible": "no está instalado el comando ping"}
    cmd = ["ping", "-n" if so == "Windows" else "-c", str(n), host]
    tiempos = [float(t.replace(",", ".")) for t in
               re.findall(r"(?:time|tiempo)\s*[=<]\s*([\d.,]+)", run(cmd, 30), re.I)]
    res = {"host": host, "enviados": n, "recibidos": len(tiempos),
           "perdida_pct": round(100 * (n - len(tiempos)) / n)}
    if tiempos:
        res.update(media_ms=round(statistics.mean(tiempos), 1),
                   max_ms=round(max(tiempos), 1),
                   jitter_ms=round(statistics.pstdev(tiempos), 1))
    return res


def dns(dominios=("google.com", "cloudflare.com", "wikipedia.org")) -> list[dict]:
    res = []
    for d in dominios:
        t0 = time.perf_counter()
        try:
            socket.getaddrinfo(d, 443)
            res.append({"dominio": d, "ms": round((time.perf_counter() - t0) * 1000, 1)})
        except OSError as e:
            res.append({"dominio": d, "error": str(e)})
    return res


# ---------------------------------------------------------------- diagnóstico


def calidad(dbm: float | None) -> str:
    if dbm is None:
        return "desconocida"
    return ("excelente" if dbm >= -50 else "buena" if dbm >= -60 else
            "aceptable" if dbm >= -67 else "débil" if dbm >= -75 else "muy débil")


def interfiere(a: dict, b: dict) -> bool:
    if a["banda"] != b["banda"] or not a["canal"] or not b["canal"]:
        return False
    if a["banda"] == "2,4 GHz":
        return abs(a["canal"] - b["canal"]) < 5  # canales de 20 MHz se solapan
    return a["canal"] == b["canal"]


def diagnostico(actual: dict | None, redes: list[dict], conect: dict) -> dict:
    # Una entrada por BSSID (o SSID+canal si no hay BSSID)
    vistos, unicas = set(), []
    for r in redes:
        k = r["bssid"] or (r["ssid"], r["canal"])
        if k not in vistos:
            vistos.add(k)
            unicas.append(r)
    redes[:] = unicas

    por_canal: dict[str, dict[int, int]] = {}
    for r in redes:
        if r["canal"]:
            por_canal.setdefault(r["banda"], {}).setdefault(r["canal"], 0)
            por_canal[r["banda"]][r["canal"]] += 1

    def carga(canal: int, b: str) -> float:
        """Suma ponderada por intensidad de las redes que interfieren."""
        ref = {"canal": canal, "banda": b}
        total = 0.0
        for r in redes:
            if r["conectada"] or not interfiere(ref, r):
                continue
            dbm = r["senal_dbm"] if r["senal_dbm"] is not None else -80
            total += max(0.1, (dbm + 95) / 45)  # -50 dBm ≈ 1, -90 dBm ≈ 0,1
        return round(total, 2)

    mejor_24 = {c: carga(c, "2,4 GHz") for c in (1, 6, 11)}
    avisos, sugerencias = [], []

    if actual:
        q = calidad(actual["senal_dbm"])
        if q in ("débil", "muy débil"):
            avisos.append(f"Señal {q} ({actual['senal_dbm']} dBm): acércate al router, "
                          "quita obstáculos o valora un repetidor/mesh.")
        seg = norm(actual["seguridad"])
        if not seg or seg in ("?",):
            pass
        elif "wep" in seg or "abierta" in seg or "open" in seg or seg in ("none", "--"):
            avisos.append(f"Tu red usa seguridad «{actual['seguridad']}»: es insegura. "
                          "Cambia a WPA2/WPA3 en el router.")
        elif "wpa" in seg and "wpa2" not in seg and "wpa3" not in seg and "rsn" not in seg:
            avisos.append("Tu red usa WPA (v1): está obsoleta. Cambia a WPA2-AES o WPA3.")
        if actual["canal"] and actual["banda"] == "2,4 GHz":
            c = actual["canal"]
            if c not in (1, 6, 11):
                sugerencias.append(f"Estás en el canal {c}, que se solapa con dos de los "
                                   "canales 1/6/11. Usa uno de esos tres.")
            optimo = min(mejor_24, key=mejor_24.get)
            if optimo != c and mejor_24[optimo] + 0.5 < carga(c, "2,4 GHz"):
                sugerencias.append(f"El canal {optimo} de 2,4 GHz está menos ocupado "
                                   f"(carga {mejor_24[optimo]} frente a {carga(c, '2,4 GHz')}).")
            if any(r["ssid"] == actual["ssid"] and r["banda"] != "2,4 GHz" for r in redes):
                sugerencias.append("Tu red también emite en 5/6 GHz: conéctate ahí si estás "
                                   "cerca del router (más velocidad, menos interferencias).")
        elif actual["canal"]:
            vecinos = carga(actual["canal"], actual["banda"])
            if vecinos >= 1.5:
                sugerencias.append(f"Hay bastantes redes en tu canal {actual['canal']} de "
                                   f"{actual['banda']} (carga {vecinos}); prueba otro canal.")
    else:
        avisos.append("No se detecta conexión wifi activa (o el sistema no expone los datos).")

    abiertas = [r["ssid"] for r in redes if norm(r["seguridad"]) in
                ("abierta", "open", "none", "--", "")]
    if abiertas:
        avisos.append("Redes abiertas cercanas (evítalas sin VPN): "
                      + ", ".join(sorted(set(abiertas))[:8]))

    for p in conect.get("ping", []):
        if "no_disponible" in p:
            avisos.append(f"No se pudo medir la latencia: {p['no_disponible']}.")
            break
        nombre = "router" if p is conect["ping"][0] and conect.get("puerta_enlace") else p["host"]
        if p["recibidos"] == 0:
            avisos.append(f"Sin respuesta de {nombre} ({p['host']}).")
        elif p["perdida_pct"] > 0:
            avisos.append(f"Pérdida de paquetes del {p['perdida_pct']} % hacia {nombre}.")
        if p.get("media_ms", 0) > (20 if nombre == "router" else 100):
            avisos.append(f"Latencia alta hacia {nombre}: {p['media_ms']} ms.")
        if p.get("jitter_ms", 0) > 30:
            avisos.append(f"Latencia inestable hacia {nombre} (jitter {p['jitter_ms']} ms).")
    lentos = [d for d in conect.get("dns", []) if d.get("ms", 0) > 150 or "error" in d]
    if lentos:
        avisos.append("DNS lento o con errores; prueba 1.1.1.1 o 8.8.8.8.")

    return {
        "calidad_senal": calidad(actual["senal_dbm"]) if actual else None,
        "redes_por_canal": {b: dict(sorted(v.items())) for b, v in por_canal.items()},
        "carga_canales_24ghz": mejor_24,
        "mejor_canal_24ghz": min(mejor_24, key=mejor_24.get),
        "avisos": avisos,
        "sugerencias": sugerencias,
    }


# ---------------------------------------------------------------- informe


def markdown(r: dict) -> str:
    a, d = r["conexion_actual"], r["diagnostico"]
    L = [f"# Análisis wifi — {r['sistema']} (fuente: {r['fuente']})", ""]
    if a:
        L += ["## Conexión actual", "",
              f"- **Red:** {a['ssid']}  ·  BSSID {a['bssid'] or '?'}",
              f"- **Banda/canal:** {a['banda']} · canal {a['canal'] or '?'}",
              f"- **Señal:** {a['senal_dbm'] if a['senal_dbm'] is not None else '?'} dBm "
              f"({d['calidad_senal']})",
              f"- **Seguridad:** {a['seguridad']}",
              f"- **Velocidad de enlace:** {a['velocidad_mbps'] or '?'} Mbps", ""]
    L += [f"## Redes cercanas ({len(r['redes'])})", "",
          "| Red | Banda | Canal | Señal (dBm) | Seguridad |", "|---|---|---|---|---|"]
    for n in sorted(r["redes"], key=lambda x: -(x["senal_dbm"] or -200))[:30]:
        marca = " ⬅" if n["conectada"] else ""
        L.append(f"| {n['ssid']}{marca} | {n['banda']} | {n['canal'] or '?'} | "
                 f"{n['senal_dbm'] if n['senal_dbm'] is not None else '?'} | {n['seguridad']} |")
    L += ["", "## Canales", ""]
    for b, v in d["redes_por_canal"].items():
        L.append(f"- **{b}:** " + ", ".join(f"c{c}: {n}" for c, n in v.items()))
    L.append("- **Ocupación 2,4 GHz:** " + ", ".join(
        f"canal {c} = {v}" for c, v in d["carga_canales_24ghz"].items())
        + f" → mejor: canal {d['mejor_canal_24ghz']} (0 = libre)")
    c = r["conectividad"]
    if c:
        L += ["", "## Conectividad", ""]
        for p in c["ping"]:
            if "no_disponible" in p:
                L.append(f"- Ping {p['host']}: no medido ({p['no_disponible']})")
                continue
            L.append(f"- Ping {p['host']}: {p.get('media_ms', '—')} ms de media, "
                     f"máx {p.get('max_ms', '—')}, jitter {p.get('jitter_ms', '—')}, "
                     f"pérdida {p['perdida_pct']} %")
        L.append("- DNS: " + (", ".join(
            f"{x['dominio']} {x.get('ms', 'error')}" + (" ms" if "ms" in x else "")
            for x in c["dns"]) or "sin datos"))
    L += ["", "## Diagnóstico", ""]
    L += [f"- ⚠️ {x}" for x in d["avisos"]] + [f"- 💡 {x}" for x in d["sugerencias"]]
    if not d["avisos"] and not d["sugerencias"]:
        L.append("- ✅ Sin problemas destacables.")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="salida en JSON")
    ap.add_argument("--sin-ping", action="store_true", help="omite ping y DNS")
    args = ap.parse_args()

    so = platform.system()
    recoger = {"Linux": linux, "Darwin": macos, "Windows": windows}.get(so)
    actual, redes, fuente = recoger() if recoger else (None, [], "sistema no soportado")

    conect: dict = {}
    if not args.sin_ping:
        gw = puerta_enlace(so)
        conect = {"puerta_enlace": gw,
                  "ping": ([ping(gw, so)] if gw else []) + [ping("1.1.1.1", so)],
                  "dns": dns()}

    resultado = {"sistema": f"{so} {platform.release()}", "fuente": fuente,
                 "conexion_actual": actual, "redes": redes, "conectividad": conect}
    resultado["diagnostico"] = diagnostico(actual, redes, conect)
    print(json.dumps(resultado, ensure_ascii=False, indent=2) if args.json
          else markdown(resultado))


if __name__ == "__main__":
    main()
