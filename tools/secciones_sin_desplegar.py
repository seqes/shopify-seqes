#!/usr/bin/env python3
"""Avisa si una seccion sin desplegar empieza a cargar archivos en todas las paginas.

Uso:
    python tools/secciones_sin_desplegar.py [carpeta del tema] [--base ARCHIVO]
                                            [--actualizar-base] [--estricto] [--json]

Solo lee archivos del tema. No visita la tienda ni necesita instalar nada
(Python 3.8 o superior, biblioteca estandar).

Que revisa:

1. Etiquetas {% stylesheet %} y {% javascript %}. Shopify junta su contenido en
   un archivo comun que se entrega en todas las paginas, aunque la seccion no
   este puesta en ninguna plantilla. En una seccion sin desplegar es un ERROR;
   en una desplegada es un aviso.
2. Archivos de assets/ que se piden en todas las paginas y que solo usan
   secciones sin desplegar. "En todas las paginas" es lo que pide el layout, un
   snippet que el layout usa, o una seccion de los grupos que el layout nombra
   (encabezado, pie, avisos). ERROR si no estan aceptados en la base.
3. Archivos comunes nuevos: lo que se pide hoy en todas las paginas y no estaba
   en la base.
   Es un aviso para mirar; pasa a ERROR si el nombre del archivo calza con una
   seccion sin desplegar (por ejemplo, mover bundle-deals.js al layout).

"Desplegada" significa: la seccion aparece, sin estar deshabilitada, en alguna
plantilla (templates/), en un grupo de secciones (sections/*.json) o fija en un
layout o plantilla con {% section %}. Tambien cuenta como desplegada la seccion
que un script o una plantilla pide por su nombre a la tienda (section_id=nombre,
sections=nombre o section: 'nombre'), como el carro lateral o la busqueda.

Lo que no ve: un archivo pedido con el nombre en una variable
({{ nombre | asset_url }}) o armado por partes. Solo reconoce nombres escritos
entre comillas.

Salida: 0 sin errores, 1 con errores (o con avisos si va --estricto), 2 si la
carpeta no es un tema.
"""
import argparse
import json
import os
import re
import sys

RE_COMENTARIO = re.compile(r"\{%-?\s*comment\s*-?%\}.*?\{%-?\s*endcomment\s*-?%\}", re.S)
RE_COMENTARIO_LINEA = re.compile(r"\{%-?\s*#.*?-?%\}", re.S)
RE_SCHEMA = re.compile(r"\{%-?\s*schema\s*-?%\}.*?\{%-?\s*endschema\s*-?%\}", re.S)
RE_ASSET = re.compile(r"""(['"])([^'"\n{}|]+?)\1\s*\|\s*asset(?:_img)?_url""")
RE_RENDER = re.compile(r"""\{%-?\s*(?:render|include)\s+(['"])([^'"]+)\1""")
RE_RENDER_LIQUID = re.compile(r"""(?:^|\{%-?\s*liquid)\s*(?:render|include)\s+(['"])([^'"]+)\1""", re.M)
RE_RENDER_DINAMICO = re.compile(r"""\{%-?\s*(?:render|include)\s+(?!block\b)[^'"\s]""")
RE_SECTION = re.compile(r"""\{%-?\s*section\s+(['"])([^'"]+)\1""")
RE_SECTIONS = re.compile(r"""\{%-?\s*sections\s+(['"])([^'"]+)\1""")
RE_PEDIDA = re.compile(
    r"""section_id=([a-z0-9][a-z0-9_-]*)"""
    r"""|sections=([a-z0-9][a-z0-9_,-]*)"""
    r"""|\bsection(?:_id|Id)?\s*:\s*['"]([a-z0-9][a-z0-9_-]*)['"]"""
)
RE_BUNDLE = re.compile(r"\{%-?\s*(stylesheet|javascript)\b")
RE_ENCABEZADO_JSON = re.compile(r"\A\s*/\*.*?\*/", re.S)


def leer(ruta):
    # utf-8-sig: en Windows algunos editores guardan con marca BOM al inicio.
    with open(ruta, encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def limpiar(texto):
    """Quita comentarios de Liquid y el bloque schema antes de buscar referencias."""
    texto = RE_COMENTARIO.sub("", texto)
    texto = RE_COMENTARIO_LINEA.sub("", texto)
    return RE_SCHEMA.sub("", texto)


def leer_json(ruta):
    return json.loads(RE_ENCABEZADO_JSON.sub("", leer(ruta), count=1))


def tipos_en_json(datos):
    """Tipos de seccion de una plantilla o grupo JSON, sin las deshabilitadas."""
    tipos = set()
    secciones = datos.get("sections") if isinstance(datos, dict) else None
    if isinstance(secciones, dict):
        for valor in secciones.values():
            if not isinstance(valor, dict) or valor.get("disabled") is True:
                continue
            tipo = valor.get("type")
            if isinstance(tipo, str) and "/" not in tipo:
                tipos.add(tipo)
    return tipos


class Tema:
    def __init__(self, raiz):
        self.raiz = raiz
        self.texto = {}  # "sections/x.liquid" -> texto limpio
        self.crudo = {}
        for carpeta in ("layout", "sections", "snippets", "templates", "blocks"):
            base = os.path.join(raiz, carpeta)
            for actual, _dirs, archivos in os.walk(base):
                for nombre in sorted(archivos):
                    if not nombre.endswith(".liquid"):
                        continue
                    rel = os.path.relpath(os.path.join(actual, nombre), raiz).replace(os.sep, "/")
                    crudo = leer(os.path.join(actual, nombre))
                    self.crudo[rel] = crudo
                    self.texto[rel] = limpiar(crudo)
        self.secciones = sorted(
            rel[len("sections/"):-len(".liquid")] for rel in self.texto if rel.startswith("sections/")
        )
        self.dinamicos = sorted(rel for rel, t in self.texto.items() if RE_RENDER_DINAMICO.search(t))
        self.json_ilegibles = []
        self.pedidas = self._pedidas()
        self.desplegadas = self._desplegadas() | set(self.pedidas)

    # -- grafo ---------------------------------------------------------------
    def snippets_de(self, rel):
        t = self.texto.get(rel, "")
        nombres = {m.group(2) for m in RE_RENDER.finditer(t)}
        nombres |= {m.group(2) for m in RE_RENDER_LIQUID.finditer(t)}
        return {"snippets/%s.liquid" % n for n in nombres}

    def alcance(self, inicio):
        """Archivos que se alcanzan desde `inicio` siguiendo render e include."""
        vistos, cola = set(), list(inicio)
        while cola:
            rel = cola.pop()
            if rel in vistos or rel not in self.texto:
                continue
            vistos.add(rel)
            cola.extend(self.snippets_de(rel))
        return vistos

    def assets_de(self, archivos):
        encontrados = set()
        for rel in archivos:
            for m in RE_ASSET.finditer(self.texto.get(rel, "")):
                encontrados.add(m.group(2).strip())
        return encontrados

    def secciones_del_layout(self):
        """Secciones que el layout pone en todas las paginas: las de los grupos que nombra con
        {% sections %} (encabezado, pie, avisos) y las fijas con {% section %}."""
        nombres = set()
        for rel, t in self.texto.items():
            if not rel.startswith("layout/"):
                continue
            nombres |= {m.group(2) for m in RE_SECTION.finditer(t)}
            for m in RE_SECTIONS.finditer(t):
                nombres |= self._grupo(m.group(2))
        return sorted(nombres & set(self.secciones))

    # -- que esta desplegado -------------------------------------------------
    def _pedidas(self):
        """Secciones que un script o un archivo liquid pide por nombre a la tienda."""
        textos = list(self.texto.values())  # sin comentarios ni schema
        carpeta = os.path.join(self.raiz, "assets")
        if os.path.isdir(carpeta):
            for nombre in sorted(os.listdir(carpeta)):
                if nombre.endswith((".js", ".js.liquid")):
                    try:
                        textos.append(leer(os.path.join(carpeta, nombre)))
                    except (OSError, UnicodeDecodeError):
                        continue
        nombres = set()
        for t in textos:
            for m in RE_PEDIDA.finditer(t):
                for grupo in m.groups():
                    if grupo:
                        nombres |= set(grupo.split(","))
        return sorted(nombres & set(self.secciones))

    def _grupo(self, nombre):
        ruta = os.path.join(self.raiz, "sections", nombre + ".json")
        if not os.path.isfile(ruta):
            return set()
        try:
            return tipos_en_json(leer_json(ruta))
        except ValueError:
            self.json_ilegibles.append("sections/%s.json" % nombre)
            return set()

    def _desplegadas(self):
        tipos = set()
        base = os.path.join(self.raiz, "templates")
        for actual, _dirs, archivos in os.walk(base):
            for nombre in sorted(archivos):
                if not nombre.endswith(".json"):
                    continue
                ruta = os.path.join(actual, nombre)
                try:
                    tipos |= tipos_en_json(leer_json(ruta))
                except ValueError:
                    self.json_ilegibles.append(os.path.relpath(ruta, self.raiz).replace(os.sep, "/"))
        carpeta = os.path.join(self.raiz, "sections")
        if os.path.isdir(carpeta):
            for nombre in sorted(os.listdir(carpeta)):
                if nombre.endswith(".json"):
                    tipos |= self._grupo(nombre[:-len(".json")])
        for rel, t in self.texto.items():
            if rel.startswith(("layout/", "templates/", "sections/", "snippets/")):
                tipos |= {m.group(2) for m in RE_SECTION.finditer(t)}
        return tipos & set(self.secciones)


def analizar(raiz, base=None):
    tema = Tema(raiz)
    base = base or {}
    layouts = [rel for rel in tema.texto if rel.startswith("layout/")]
    en_layout = tema.secciones_del_layout()
    comunes_archivos = tema.alcance(layouts + ["sections/%s.liquid" % s for s in en_layout])
    comunes = tema.assets_de(comunes_archivos)

    desplegadas = set(tema.desplegadas)
    sin_desplegar = [s for s in tema.secciones if s not in desplegadas]
    arch_desplegadas = tema.alcance("sections/%s.liquid" % s for s in desplegadas) | comunes_archivos
    por_seccion = {s: tema.alcance(["sections/%s.liquid" % s]) for s in sin_desplegar}
    # Lo que piden las secciones puestas en alguna plantilla. Las del encabezado y el pie no cuentan
    # aqui: lo que ellas piden ya es "en todas las paginas".
    de_pagina = [s for s in desplegadas if s not in en_layout]
    assets_desplegadas = tema.assets_de(tema.alcance("sections/%s.liquid" % s for s in de_pagina))

    errores, avisos = [], []

    # 1. etiquetas que Shopify junta en un archivo comun
    for rel in sorted(tema.texto):
        etiquetas = sorted({m.group(1) for m in RE_BUNDLE.finditer(tema.texto[rel])})
        if not etiquetas:
            continue
        nombres = " y ".join("{%% %s %%}" % e for e in etiquetas)
        if rel in arch_desplegadas:
            avisos.append("%s usa %s: su contenido se entrega en todas las paginas." % (rel, nombres))
        else:
            quien = sorted(s for s, arch in por_seccion.items() if rel in arch)
            detalle = (" (lo usan solo secciones sin desplegar: %s)" % ", ".join(quien)) if quien else ""
            errores.append(
                "%s usa %s y no esta desplegado%s: Shopify igual entrega ese contenido en todas las paginas."
                % (rel, nombres, detalle)
            )

    # 2. archivos comunes que solo usan secciones sin desplegar
    aceptados = set(base.get("compartidos_aceptados", []))
    usan = {}
    for s, arch in por_seccion.items():
        for a in tema.assets_de(arch - comunes_archivos):
            usan.setdefault(a, []).append(s)
    compartidos = sorted(a for a in comunes if a in usan and a not in assets_desplegadas)
    for a in compartidos:
        if a not in aceptados:
            errores.append(
                "assets/%s se pide en todas las paginas y solo lo usan secciones sin desplegar: %s."
                % (a, ", ".join(sorted(usan[a])))
            )

    # 3. archivos comunes nuevos respecto de la base
    if "comunes" in base:
        conocidos = set(base["comunes"])
        nombres_sin = set(sin_desplegar)
        for a in sorted(comunes - conocidos):
            raiz_nombre = a.split("/")[-1].split(".")[0]
            calza = sorted(s for s in nombres_sin if raiz_nombre == s or raiz_nombre.startswith(s + "-"))
            if calza:
                errores.append(
                    "assets/%s es nuevo en todas las paginas y su nombre calza con una seccion sin desplegar: %s."
                    % (a, ", ".join(calza))
                )
            elif a not in compartidos:
                avisos.append("assets/%s es nuevo en todas las paginas (no estaba en la base)." % a)

    for rel in tema.json_ilegibles:
        avisos.append("%s no se pudo leer como JSON: sus secciones no se contaron." % rel)

    return {
        "secciones": len(tema.secciones),
        "desplegadas": sorted(desplegadas),
        "pedidas_por_nombre": list(tema.pedidas),
        "en_todas_las_paginas": en_layout,
        "sin_desplegar": sin_desplegar,
        "comunes": sorted(comunes),
        "compartidos": compartidos,
        "dinamicos": tema.dinamicos,
        "errores": errores,
        "avisos": avisos,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("tema", nargs="?", default=".", help="carpeta del tema (por defecto, la actual)")
    p.add_argument("--base", help="archivo con lo aceptado (por defecto, el .base.json junto a este script)")
    p.add_argument("--actualizar-base", action="store_true", help="guarda el estado de hoy como aceptado")
    p.add_argument("--estricto", action="store_true", help="los avisos tambien hacen fallar")
    p.add_argument("--json", action="store_true", help="imprime el resultado completo en JSON")
    args = p.parse_args(argv)

    if not os.path.isdir(os.path.join(args.tema, "sections")) or not os.path.isdir(os.path.join(args.tema, "layout")):
        print("No parece un tema de Shopify (faltan sections/ o layout/): %s" % args.tema, file=sys.stderr)
        return 2

    ruta_base = args.base or os.path.splitext(os.path.abspath(__file__))[0] + ".base.json"
    base = {}
    if os.path.isfile(ruta_base) and not args.actualizar_base:
        base = json.loads(leer(ruta_base))

    r = analizar(args.tema, base)

    if args.actualizar_base:
        nueva = {"comunes": r["comunes"], "compartidos_aceptados": r["compartidos"]}
        with open(ruta_base, "w", encoding="utf-8", newline="\n") as f:
            json.dump(nueva, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print("Base actualizada: %s (%d archivos comunes, %d compartidos aceptados)."
              % (ruta_base, len(nueva["comunes"]), len(nueva["compartidos_aceptados"])))
        # Las etiquetas stylesheet/javascript no se aceptan por base: se siguen informando.
        r = analizar(args.tema, nueva)

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("Secciones: %d (%d desplegadas, %d sin desplegar). Archivos comunes a todas las paginas: %d."
              % (r["secciones"], len(r["desplegadas"]), len(r["sin_desplegar"]), len(r["comunes"])))
        if not base and not args.actualizar_base:
            print("Sin base: no se comparan archivos comunes nuevos. Crea una con --actualizar-base.")
        if r["dinamicos"]:
            print("Nota: %d archivos usan render o include con nombre variable; esas rutas no se siguen."
                  % len(r["dinamicos"]))
        for e in r["errores"]:
            print("ERROR: " + e)
        for a in r["avisos"]:
            print("AVISO: " + a)
        if not r["errores"] and not r["avisos"]:
            print("OK: ninguna seccion sin desplegar carga archivos en todas las paginas.")

    if r["errores"] or (args.estricto and r["avisos"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
