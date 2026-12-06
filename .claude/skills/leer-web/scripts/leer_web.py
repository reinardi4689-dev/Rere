#!/usr/bin/env python3
"""Descarga una página web y la convierte en Markdown legible.

Solo usa la biblioteca estándar de Python. Opcionalmente usa Playwright
(--render) para páginas que se construyen con JavaScript.

Uso:
    python3 leer_web.py URL [--enlaces] [--max-chars N] [--json] [--render]
                            [--todo] [--html-local ARCHIVO]
"""

import argparse
import gzip
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
import zlib
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 leer-web/1.0"
)

# Etiquetas cuyo contenido nunca es texto de lectura.
SIEMPRE_FUERA = {"script", "style", "noscript", "template", "svg", "canvas",
                 "iframe", "object", "embed", "head", "select", "button"}
# Etiquetas de "decoración" de la página (menús, pies...) que se quitan en modo lectura.
RUIDO = {"nav", "footer", "aside", "form", "header", "dialog"}
RUIDO_CLASES = re.compile(
    r"(^|[\s_-])(nav|navbar|menu|footer|sidebar|cookie|banner|advert|ads?|"
    r"promo|share|social|newsletter|subscribe|breadcrumb|related|comments?|"
    r"popup|modal|paywall|freemium|regwall|piano|meter(ed)?|"
    r"subscri\w*|suscri\w*|signup|sign-in-wall)([\s_-]|$)", re.I)
ENLACES_COMPARTIR = re.compile(
    r"(whatsapp\.com/send|wa\.me/|facebook\.com/(dialog|sharer)|twitter\.com/(intent|share)|"
    r"x\.com/intent|linkedin\.com/(share|cws/share)|t\.me/share|telegram\.me/share|"
    r"pinterest\.[a-z.]+/pin/create|reddit\.com/submit|bsky\.app/intent|"
    r"#comments?(_container)?$)", re.I)
TEXTOS_RUIDO = re.compile(
    r"^(compartir|share|tuitear|tweet|ir a (los )?comentarios|ver comentarios|"
    r"saltar al contenido|skip to (main )?content|copiar enlace|copy link)\b", re.I)


def enlace_de_ruido(href, texto, modo_lectura):
    """Botones de compartir, 'ir a comentarios' y similares."""
    return modo_lectura and bool(ENLACES_COMPARTIR.search(href) or TEXTOS_RUIDO.match(texto))


BLOQUE = {"p", "div", "section", "article", "main", "ul", "ol", "table",
          "blockquote", "pre", "figure", "figcaption", "dl", "dd", "dt",
          "h1", "h2", "h3", "h4", "h5", "h6", "tr", "br", "hr", "li"}
VACIAS = {"br", "hr", "img", "meta", "link", "input", "source", "area",
          "base", "col", "wbr", "track", "param"}


def contexto_ssl():
    for var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        ruta = os.environ.get(var)
        if ruta and os.path.exists(ruta):
            return ssl.create_default_context(cafile=ruta)
    if os.path.exists("/root/.ccr/ca-bundle.crt"):
        return ssl.create_default_context(cafile="/root/.ccr/ca-bundle.crt")
    return ssl.create_default_context()


def descargar(url, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=contexto_ssl()) as r:
        datos = r.read()
        enc = (r.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip":
            datos = gzip.decompress(datos)
        elif enc == "deflate":
            try:
                datos = zlib.decompress(datos)
            except zlib.error:
                datos = zlib.decompress(datos, -zlib.MAX_WBITS)
        return r.geturl(), r.status, r.headers.get("Content-Type", ""), datos


def renderizar(url, timeout=30):
    """Obtiene el HTML tras ejecutar JavaScript, con Playwright si está instalado."""
    from playwright.sync_api import sync_playwright  # noqa: import opcional
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pag = nav.new_page(user_agent=USER_AGENT)
        resp = pag.goto(url, timeout=timeout * 1000, wait_until="networkidle")
        html = pag.content()
        final, estado = pag.url, (resp.status if resp else 200)
        nav.close()
    return final, estado, "text/html; charset=utf-8", html.encode("utf-8")


def decodificar(datos, content_type):
    m = re.search(r"charset=([\w.-]+)", content_type or "", re.I)
    candidatos = [m.group(1)] if m else []
    m = re.search(rb"<meta[^>]+charset=[\"']?([\w.-]+)", datos[:4096], re.I)
    if m:
        candidatos.append(m.group(1).decode("ascii", "ignore"))
    candidatos += ["utf-8", "cp1252", "latin-1"]
    for cs in candidatos:
        try:
            return datos.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return datos.decode("utf-8", "replace")


class Extractor(HTMLParser):
    def __init__(self, base, modo_lectura=True):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.modo_lectura = modo_lectura
        self.meta = {"titulo": "", "descripcion": "", "idioma": "",
                     "canonica": "", "autor": "", "fecha": ""}
        self.enlaces = []
        self.salida = []          # fragmentos de Markdown
        self.saltar = 0           # profundidad dentro de zonas ignoradas
        self.pila = []            # etiquetas abiertas (tag, saltaba)
        self.en_titulo = False
        self.en_pre = 0
        self.listas = []          # ("ul"|"ol", contador)
        self.enlace = None        # [href, texto]
        self.celdas = None
        self.filas = None

    # -- utilidades
    def _ignorar(self, tag, attrs):
        if tag in SIEMPRE_FUERA:
            return True
        a = dict(attrs)
        if a.get("hidden") is not None or a.get("aria-hidden") == "true":
            return True
        if "display:none" in (a.get("style") or "").replace(" ", ""):
            return True
        if self.modo_lectura:
            if tag in RUIDO:
                return True
            if a.get("role") in ("navigation", "banner", "contentinfo",
                                 "complementary", "dialog"):
                return True
            clases = " ".join(filter(None, [a.get("class"), a.get("id")]))
            if clases and RUIDO_CLASES.search(clases) and tag in ("div", "section", "ul", "span"):
                return True
        return False

    def _escribir(self, texto):
        if self.celdas is not None:
            self.celdas[-1] += texto
        elif self.enlace is not None:
            self.enlace[1] += texto
        else:
            self.salida.append(texto)

    def _cerrar_marca(self, marca):
        """Cierra negrita/cursiva sin dejar espacios dentro ni marcas vacías."""
        def fusionar(texto):
            sin = texto.rstrip(" \t")
            espacio = texto[len(sin):]
            if sin.endswith(marca):          # no había nada dentro: quitar la apertura
                return sin[:-len(marca)] + espacio
            return sin + marca + espacio
        if self.celdas is not None:
            self.celdas[-1] = fusionar(self.celdas[-1])
        elif self.enlace is not None:
            self.enlace[1] = fusionar(self.enlace[1])
        else:
            cola = ""
            while self.salida and not cola.strip():
                cola = self.salida.pop() + cola
            self.salida.append(fusionar(cola))

    def _salto(self, n=2):
        if self.celdas is not None or self.enlace is not None:
            return
        cola = "".join(self.salida[-4:])
        if not self.salida:
            return
        existentes = len(cola) - len(cola.rstrip("\n"))
        if existentes < n:
            self.salida.append("\n" * (n - existentes))

    # -- eventos del parser
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self.en_titulo = True
        elif tag == "html" and a.get("lang"):
            self.meta["idioma"] = a["lang"]
        elif tag == "meta":
            nombre = (a.get("name") or a.get("property") or "").lower()
            cont = (a.get("content") or "").strip()
            if nombre in ("description", "og:description") and not self.meta["descripcion"]:
                self.meta["descripcion"] = cont
            elif nombre in ("author", "article:author") and not self.meta["autor"]:
                self.meta["autor"] = cont
            elif nombre in ("article:published_time", "date", "dc.date") and not self.meta["fecha"]:
                self.meta["fecha"] = cont
            elif nombre == "og:title" and not self.meta["titulo"]:
                self.meta["titulo"] = cont
        elif tag == "link" and "canonical" in (a.get("rel") or "").lower():
            self.meta["canonica"] = urljoin(self.base, a.get("href") or "")

        if tag in VACIAS:
            if self.saltar:
                return
            if tag == "br":
                self._escribir("  \n")
            elif tag == "hr":
                self._salto()
                self._escribir("---")
                self._salto()
            elif tag == "img":
                alt = (a.get("alt") or "").strip()
                if alt:
                    self._escribir(f"[Imagen: {alt}]")
            return

        ignorar = self.saltar > 0 or self._ignorar(tag, attrs)
        self.pila.append((tag, ignorar and self.saltar == 0))
        if ignorar:
            self.saltar += 1
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._salto()
            self._escribir("#" * int(tag[1]) + " ")
        elif tag in ("p", "div", "section", "article", "main", "figure", "dl"):
            self._salto()
        elif tag in ("ul", "ol"):
            self.listas.append([tag, 0])
            self._salto(1)
        elif tag == "li":
            sangria = "  " * max(len(self.listas) - 1, 0)
            if self.listas and self.listas[-1][0] == "ol":
                self.listas[-1][1] += 1
                marca = f"{self.listas[-1][1]}. "
            else:
                marca = "- "
            self._salto(1)
            self._escribir(sangria + marca)
        elif tag == "blockquote":
            self._salto()
            self._escribir("> ")
        elif tag == "pre":
            self.en_pre += 1
            self._salto()
            self._escribir("```\n")
        elif tag == "code" and not self.en_pre:
            self._escribir("`")
        elif tag in ("strong", "b"):
            self._escribir("**")
        elif tag in ("em", "i"):
            self._escribir("*")
        elif tag == "a" and self.celdas is None:
            href = a.get("href") or ""
            if href and not href.startswith(("javascript:", "#", "mailto:")):
                self.enlace = [urljoin(self.base, href), ""]
        elif tag == "table":
            self.filas = []
            self._salto()
        elif tag == "tr" and self.filas is not None:
            self.celdas = []
        elif tag in ("td", "th") and self.celdas is not None:
            self.celdas.append("")
        elif tag in ("dt",):
            self._salto(1)
            self._escribir("**")
        elif tag == "dd":
            self._salto(1)
            self._escribir(": ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.en_titulo = False
        if tag in VACIAS:
            return
        # cerrar hasta encontrar la etiqueta (HTML mal formado)
        if not any(t == tag for t, _ in self.pila):
            return
        while self.pila:
            t, _ = self.pila.pop()
            if self.saltar:
                self.saltar -= 1
            else:
                self._cerrar(t)
            if t == tag:
                return

    def _cerrar(self, tag):
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "blockquote", "figure"):
            self._salto()
        elif tag in ("ul", "ol"):
            if self.listas:
                self.listas.pop()
            self._salto()
        elif tag == "pre":
            self.en_pre = max(self.en_pre - 1, 0)
            self._escribir("\n```")
            self._salto()
        elif tag == "code" and not self.en_pre:
            self._escribir("`")
        elif tag in ("strong", "b", "dt"):
            self._cerrar_marca("**")
        elif tag in ("em", "i"):
            self._cerrar_marca("*")
        elif tag == "a" and self.enlace is not None:
            href, texto = self.enlace
            self.enlace = None
            texto = re.sub(r"\s+", " ", texto).strip()
            if texto and not enlace_de_ruido(href, texto, self.modo_lectura):
                self.enlaces.append((texto, href))
                self._escribir(f"[{texto}]({href})")
        elif tag in ("td", "th"):
            pass
        elif tag == "tr" and self.celdas is not None:
            fila = [re.sub(r"\s+", " ", c).strip().replace("|", "\\|") for c in self.celdas]
            self.celdas = None
            if any(fila) and self.filas is not None:
                self.filas.append(fila)
        elif tag == "table" and self.filas is not None:
            filas, self.filas = self.filas, None
            if filas:
                ancho = max(len(f) for f in filas)
                filas = [f + [""] * (ancho - len(f)) for f in filas]
                lineas = ["| " + " | ".join(filas[0]) + " |",
                          "|" + " --- |" * ancho]
                lineas += ["| " + " | ".join(f) + " |" for f in filas[1:]]
                self._escribir("\n".join(lineas))
            self._salto()

    def handle_data(self, data):
        if self.en_titulo:
            self.meta["titulo"] = self.meta["titulo"] or data.strip()
            return
        if self.saltar:
            return
        if self.en_pre:
            self._escribir(data)
        else:
            texto = re.sub(r"\s+", " ", data)
            if not self.salida or self.salida[-1].endswith("\n"):
                texto = texto.lstrip()
            if texto.strip() or (texto and self.salida and not self.salida[-1].endswith((" ", "\n"))):
                self._escribir(texto)

    def markdown(self):
        md = "".join(self.salida)
        md = re.sub(r"[ \t]+\n", "\n", md)
        md = md.replace("****", "")  # negritas vacías
        # Párrafo de adelanto cortado con "..." por un muro de pago: unirlo con su continuación.
        md = re.sub(r"\s*(\.\.\.|…)\n\n(?=[a-záéíóúüñ])", " ", md)
        md = re.sub(r"\n{3,}", "\n\n", md)
        return md.strip()


def recortar_contenido(html):
    """Si hay <article> o <main>, quedarse solo con ese fragmento."""
    for etiqueta in ("article", "main"):
        trozos = re.findall(rf"<{etiqueta}\b[^>]*>.*?</{etiqueta}>", html, re.I | re.S)
        if trozos:
            mejor = max(trozos, key=len)
            if len(re.sub(r"<[^>]+>", "", mejor)) > 500:
                return mejor
    return None


def procesar(html, url, todo=False):
    meta_p = Extractor(url, modo_lectura=False)
    cabecera = re.search(r"<head\b.*?</head>", html, re.I | re.S)
    meta_p.feed(cabecera.group(0).replace("<head", "<div", 1) if cabecera else html[:20000])
    # el <head> se ignora como contenido, pero su meta se recoge en starttag
    fragmento = None if todo else recortar_contenido(html)
    ext = Extractor(url, modo_lectura=not todo)
    ext.feed(fragmento or html)
    ext.close()
    meta = {k: v or meta_p.meta.get(k, "") for k, v in ext.meta.items()}
    for k, v in meta_p.meta.items():
        meta[k] = meta[k] or v
    return meta, ext.markdown(), ext.enlaces


def main():
    ap = argparse.ArgumentParser(description="Lee una página web y la devuelve en Markdown.")
    ap.add_argument("url", nargs="?", help="URL de la página (sin esquema se asume https://)")
    ap.add_argument("--enlaces", action="store_true", help="añade al final la lista de enlaces")
    ap.add_argument("--max-chars", type=int, default=40000,
                    help="recorta el texto a N caracteres (0 = sin límite; por defecto 40000)")
    ap.add_argument("--json", action="store_true", help="salida en JSON")
    ap.add_argument("--render", action="store_true",
                    help="ejecuta JavaScript con Playwright antes de extraer")
    ap.add_argument("--todo", action="store_true",
                    help="no quitar menús, pies ni barras laterales")
    ap.add_argument("--html-local", metavar="ARCHIVO",
                    help="procesa un archivo HTML ya descargado en vez de la URL")
    ap.add_argument("--guardar", metavar="ARCHIVO",
                    help="si la URL no es HTML (PDF, imagen...), guárdala aquí")
    args = ap.parse_args()

    if not args.url and not args.html_local:
        ap.error("indica una URL o --html-local")

    url = args.url or ""
    if url and not urlparse(url).scheme:
        url = "https://" + url

    try:
        if args.html_local:
            with open(args.html_local, "rb") as f:
                datos = f.read()
            final, estado, ctype = url or "file://" + os.path.abspath(args.html_local), 200, "text/html"
        elif args.render:
            final, estado, ctype, datos = renderizar(url)
        else:
            final, estado, ctype, datos = descargar(url)
    except urllib.error.HTTPError as e:
        print(f"ERROR HTTP {e.code} al leer {url}: {e.reason}", file=sys.stderr)
        sys.exit(2)
    except ImportError:
        print("ERROR: --render necesita Playwright (pip install playwright).", file=sys.stderr)
        sys.exit(3)
    except Exception as e:  # red, DNS, TLS, timeout...
        print(f"ERROR al leer {url}: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)

    tipo = ctype.split(";")[0].strip().lower()
    if tipo and not any(t in tipo for t in ("html", "xml", "text/plain")):
        destino = args.guardar
        if destino:
            with open(destino, "wb") as f:
                f.write(datos)
        info = {"url": final, "estado": estado, "tipo": tipo, "bytes": len(datos),
                "guardado_en": destino or None,
                "aviso": "El contenido no es HTML. Usa --guardar ARCHIVO y ábrelo con la "
                         "herramienta adecuada (p. ej. la skill pdf para PDFs)."}
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    html = decodificar(datos, ctype)
    if tipo == "text/plain":
        meta, md, enlaces = {"titulo": "", "descripcion": ""}, html.strip(), []
    else:
        meta, md, enlaces = procesar(html, final, todo=args.todo)
    meta = {k: unescape(v) for k, v in meta.items()}

    total = len(md)
    probable_js = total < 300 and not args.render and re.search(
        r"<script|id=[\"'](root|app|__next)[\"']", html, re.I)

    recortado = False
    if args.max_chars and len(md) > args.max_chars:
        corte = md[:args.max_chars]
        md, recortado = (corte.rsplit("\n", 1)[0] if "\n" in corte else corte), True

    if args.json:
        print(json.dumps({
            "url": final, "estado": estado, **meta, "caracteres": total,
            "recortado": recortado, "posible_pagina_js": bool(probable_js),
            "markdown": md,
            "enlaces": [{"texto": t, "url": u} for t, u in enlaces] if args.enlaces else None,
        }, ensure_ascii=False, indent=2))
        return

    print(f"# {meta.get('titulo') or final}\n")
    datos_meta = [("URL", final), ("Descripción", meta.get("descripcion")),
                  ("Autor", meta.get("autor")), ("Fecha", meta.get("fecha")),
                  ("Idioma", meta.get("idioma"))]
    for k, v in datos_meta:
        if v:
            print(f"> **{k}:** {v}  ")
    print("\n---\n")
    print(md)
    if recortado:
        print(f"\n\n[… texto recortado a {args.max_chars} caracteres; usa --max-chars 0 para verlo entero]")
    if probable_js:
        print("\n\n[Aviso: apenas hay texto; la página probablemente se genera con JavaScript. "
              "Repite con --render.]")
    if args.enlaces and enlaces:
        print("\n\n## Enlaces\n")
        vistos = set()
        for t, u in enlaces:
            if u not in vistos:
                vistos.add(u)
                print(f"- [{t}]({u})")


if __name__ == "__main__":
    main()
