"""Elige que pruebas de navegador corren segun los archivos del tema que cambiaron (Rai, 2026-12-10).

Rai: "no hay que revisar toda la pagina completa, sino solamente la pagina que modificamos". La suite completa
tarda mas de una hora y casi nunca se toca toda la web. Este modulo sigue cada archivo cambiado hasta las
plantillas (templates/*.json) que lo usan y de ahi a las pruebas de esas paginas:

  templates/X.json             -> la plantilla X
  sections/S.liquid            -> las plantillas con "type": "S" (si vive en un grupo de header/footer: toda la web)
  snippets/N.liquid            -> quien hace render/include 'N', y asi hacia arriba
  assets/F                     -> quien nombra F, y asi hacia arriba (una imagen que nadie usa no gatilla nada)
  layout/, config/, locales/   -> toda la web (se corre todo)
  tests/, *.md, archivos sueltos de la raiz -> nada

Ademas: un archivo del flujo de compra (cart, price, money, sq-ofertas, sq-bundle, sq-cuotas, product-form...)
agrega carrito, codigos y formato. Una seccion, snippet o JS/CSS que no nombra ningun archivo (se carga desde JS
con ?section_id=) corre todo. Una plantilla sin prueba propia (p. ej. page.quienes-somos) se informa para mirarla
a mano.
"""
import re
import subprocess
from pathlib import Path

TODA_LA_WEB = "*"
# Plantilla -> pruebas de pruebas.py que la cubren.
PRUEBAS_POR_PLANTILLA = {
    "index": ["home"],
    "product.crema-corporal-bebe": ["crema"],
    "product.shampoo-bebe": ["shampoo"],
    "cart": ["carrito", "codigos", "formato"],
}
# Archivos del flujo de compra de la ficha (ofertas por cantidad, complemento, cuotas, formulario, precios): sus
# pruebas agregan al carrito desde la ficha de la crema, asi que arrastran carrito, codigos y formato (revision
# 2026-12-10).
COMPRA = re.compile(r"cart|price|money|sq-ofertas|sq-bundle|sq-cuotas|product-form|buy-buttons|add-to-cart")
# Archivos que se cargan por nombre desde JS (Section Rendering API, ?section_id=...) no aparecen en ningun
# texto: si un archivo de estas carpetas no lo usa nadie, se corre todo en vez de "nada que probar".
DINAMICOS = ("sections/", "snippets/", "blocks/")
CODIGO_ASSET = (".js", ".css", ".liquid")
GLOBALES = ("layout/", "config/", "locales/")
SIN_EFECTO = ("tests/", ".github/", "context/", "node_modules/")
TEXTO = (".liquid", ".json")


def _git(raiz, *args):
    return subprocess.run(["git", "-C", str(raiz), *args], capture_output=True, text=True, check=True).stdout


def archivos_cambiados(raiz, ref):
    """Archivos que difieren del punto en que la rama se separo de `ref` (commits + cambios sin commitear)."""
    base = _git(raiz, "merge-base", ref, "HEAD").strip()
    nombres = set(_git(raiz, "diff", "--name-only", base).split())
    nombres |= set(_git(raiz, "ls-files", "--others", "--exclude-standard").split())
    return sorted(nombres)


class Tema:
    def __init__(self, raiz):
        self.raiz = Path(raiz)
        self._textos = {}
        for carpeta in ("layout", "sections", "snippets", "templates", "blocks"):
            for f in (self.raiz / carpeta).glob("**/*"):
                if f.is_file() and f.suffix in TEXTO:
                    self._textos[f.relative_to(self.raiz).as_posix()] = f.read_text(encoding="utf-8", errors="replace")

    def quien_usa(self, archivo):
        """Archivos del tema que usan `archivo` directamente."""
        p = Path(archivo)
        if archivo.startswith("snippets/"):
            patron = re.compile(r"(render|include)\s+['\"]" + re.escape(p.stem) + r"['\"]")
        elif archivo.startswith("sections/") or archivo.startswith("blocks/"):
            patron = re.compile(r"\"type\"\s*:\s*\"" + re.escape(p.stem) + r"\"|section\s+['\"]" + re.escape(p.stem) + r"['\"]")
        elif archivo.startswith("assets/"):
            nombre = p.name[:-len(".liquid")] if p.name.endswith(".liquid") else p.name
            patron = re.compile(re.escape(nombre))
        else:
            return []
        return [r for r, t in self._textos.items() if r != archivo and patron.search(t)]

    def plantillas(self, archivo, vistos=None):
        """Plantillas afectadas por `archivo`, o {TODA_LA_WEB}."""
        vistos = vistos if vistos is not None else set()
        if archivo in vistos:
            return set()
        vistos.add(archivo)
        if archivo.startswith(SIN_EFECTO) or "/" not in archivo:
            return set()
        if archivo.startswith(GLOBALES):
            return {TODA_LA_WEB}
        if archivo.startswith("templates/"):
            return {Path(archivo).name.split(".json")[0].split(".liquid")[0]}
        if archivo.startswith("sections/") and archivo.endswith(".json"):  # grupos de header/footer/overlay
            return {TODA_LA_WEB}
        salida = set()
        for usuario in self.quien_usa(archivo):
            salida |= self.plantillas(usuario, vistos)
        return salida


def elegir(raiz, ref, todas):
    """Devuelve (pruebas a correr en el orden de `todas`, detalle para el informe)."""
    cambiados = archivos_cambiados(raiz, ref)
    tema = Tema(raiz)
    plantillas, pruebas, por_archivo = set(), set(), {}
    for a in cambiados:
        pl = tema.plantillas(a)
        nombre = Path(a).name.lower()
        dinamico = a.startswith(DINAMICOS) or (a.startswith("assets/") and nombre.endswith(CODIGO_ASSET))
        if not pl and dinamico and (Path(raiz) / a).exists():
            pl = {TODA_LA_WEB}
        if COMPRA.search(nombre) and not a.startswith(SIN_EFECTO):
            pruebas |= {"carrito", "codigos", "formato"}
        por_archivo[a] = sorted(pl)
        plantillas |= pl
    sin_prueba = []
    if TODA_LA_WEB in plantillas:
        pruebas = set(todas)
    else:
        for pl in sorted(plantillas):
            if pl in PRUEBAS_POR_PLANTILLA:
                pruebas |= set(PRUEBAS_POR_PLANTILLA[pl])
            else:
                sin_prueba.append(pl)
    detalle = {"ref": ref, "archivos": por_archivo, "plantillas": sorted(plantillas),
               "sin_prueba_mirar_a_mano": sin_prueba}
    return [t for t in todas if t in pruebas], detalle
