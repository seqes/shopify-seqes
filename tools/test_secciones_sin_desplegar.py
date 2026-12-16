#!/usr/bin/env python3
"""Pruebas de tools/secciones_sin_desplegar.py. Uso: python tools/test_secciones_sin_desplegar.py

Arman temas de mentira en una carpeta temporal del sistema; no leen el tema real
ni visitan la tienda.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secciones_sin_desplegar as rev  # noqa: E402

LAYOUT = """<html><head>
{{ 'app.css' | asset_url | stylesheet_tag }}
{% render 'head-preload' %}
</head><body>{% sections 'header-group' %}{{ content_for_layout }}
<script src="{{ 'app.js' | asset_url }}" defer></script></body></html>"""


def tema(archivos):
    raiz = tempfile.mkdtemp(prefix="sq-secciones-")
    base = {
        "layout/theme.liquid": LAYOUT,
        "snippets/head-preload.liquid": "<link rel=preload href=\"{{ 'fuente.woff2' | asset_url }}\">",
        "sections/header.liquid": "{{ 'header.css' | asset_url | stylesheet_tag }}{% schema %}{\"name\":\"h\"}{% endschema %}",
        "sections/header-group.json": json.dumps({"sections": {"h": {"type": "header"}}, "order": ["h"]}),
        "sections/hero.liquid": "{{ 'hero.css' | asset_url | stylesheet_tag }}{% render 'boton' %}",
        "snippets/boton.liquid": "<a>{{ 'boton.js' | asset_url }}</a>",
        "sections/mapa.liquid": "<script src=\"{{ 'map.js' | asset_url }}\"></script>{% render 'tarjeta' %}",
        "snippets/tarjeta.liquid": "{{ 'tarjeta.css' | asset_url | stylesheet_tag }}",
        "templates/index.json": "/* auto */\n" + json.dumps({"sections": {"a": {"type": "hero"}}, "order": ["a"]}),
    }
    base.update(archivos)
    for rel, contenido in base.items():
        if contenido is None:
            continue
        ruta = os.path.join(raiz, rel)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(contenido)
    return raiz


class Clasificacion(unittest.TestCase):
    def test_desplegadas_y_sin_desplegar(self):
        r = rev.analizar(tema({}))
        self.assertEqual(r["desplegadas"], ["header", "hero"])
        self.assertEqual(r["sin_desplegar"], ["mapa"])
        self.assertEqual(r["errores"], [])
        self.assertEqual(r["avisos"], [])

    def test_archivos_comunes_incluyen_snippets_del_layout(self):
        r = rev.analizar(tema({}))
        self.assertEqual(r["comunes"], ["app.css", "app.js", "fuente.woff2", "header.css"])
        self.assertEqual(r["en_todas_las_paginas"], ["header"])

    def test_seccion_deshabilitada_no_cuenta_como_desplegada(self):
        plantilla = json.dumps({"sections": {"a": {"type": "hero"}, "b": {"type": "mapa", "disabled": True}}})
        r = rev.analizar(tema({"templates/index.json": plantilla}))
        self.assertIn("mapa", r["sin_desplegar"])

    def test_seccion_fija_en_layout_cuenta_como_desplegada(self):
        r = rev.analizar(tema({"layout/theme.liquid": LAYOUT + "{% section 'mapa' %}"}))
        self.assertIn("mapa", r["desplegadas"])

    def test_bloques_de_app_no_son_secciones_del_tema(self):
        plantilla = json.dumps({"sections": {"a": {"type": "hero"}, "x": {"type": "shopify://apps/klaviyo/blocks/form/1"}}})
        r = rev.analizar(tema({"templates/index.json": plantilla}))
        self.assertEqual(r["desplegadas"], ["header", "hero"])

    def test_seccion_pedida_por_un_script_cuenta_como_desplegada(self):
        r = rev.analizar(tema({
            "sections/carro-lateral.liquid": "<div></div>",
            "sections/burbuja.liquid": "<i></i>",
            "sections/buscador.liquid": "<ul></ul>",
            "assets/app.js": "fetch(`/search?q=x&section_id=buscador`)\n"
                             "return [{ id: 'x', section: 'carro-lateral' }]\n"
                             "fetch('/?sections=burbuja,no-existe')\n",
        }))
        self.assertEqual(r["pedidas_por_nombre"], ["burbuja", "buscador", "carro-lateral"])
        self.assertEqual(r["sin_desplegar"], ["mapa"])

    def test_nombre_suelto_en_un_script_no_cuenta_como_pedida(self):
        r = rev.analizar(tema({"assets/app.js": "const mapa = 'mapa'; // mapa"}))
        self.assertEqual(r["pedidas_por_nombre"], [])
        self.assertEqual(r["sin_desplegar"], ["mapa"])

    def test_plantilla_json_rota_da_aviso(self):
        r = rev.analizar(tema({"templates/page.json": "{ esto no es json"}))
        self.assertTrue(any("templates/page.json" in a for a in r["avisos"]))


class EtiquetasComunes(unittest.TestCase):
    def test_stylesheet_en_seccion_sin_desplegar_es_error(self):
        r = rev.analizar(tema({"sections/mapa.liquid": "{% stylesheet %}.m{color:red}{% endstylesheet %}"}))
        self.assertEqual(len(r["errores"]), 1)
        self.assertIn("sections/mapa.liquid", r["errores"][0])

    def test_javascript_en_snippet_solo_de_seccion_sin_desplegar_es_error(self):
        r = rev.analizar(tema({"snippets/tarjeta.liquid": "{%- javascript -%}x(){% endjavascript %}"}))
        self.assertEqual(len(r["errores"]), 1)
        self.assertIn("snippets/tarjeta.liquid", r["errores"][0])
        self.assertIn("mapa", r["errores"][0])

    def test_stylesheet_en_seccion_desplegada_es_aviso(self):
        r = rev.analizar(tema({"sections/hero.liquid": "{% stylesheet %}.h{}{% endstylesheet %}"}))
        self.assertEqual(r["errores"], [])
        self.assertEqual(len(r["avisos"]), 1)

    def test_etiqueta_comentada_no_cuenta(self):
        r = rev.analizar(tema({"sections/mapa.liquid": "{% comment %}{% stylesheet %}{% endstylesheet %}{% endcomment %}"}))
        self.assertEqual(r["errores"], [])

    def test_etiqueta_style_normal_no_cuenta(self):
        r = rev.analizar(tema({"sections/mapa.liquid": "{% style %}.m{}{% endstyle %}<style>.a{}</style>"}))
        self.assertEqual(r["errores"], [])


class ArchivosDelLayout(unittest.TestCase):
    def test_layout_pide_archivo_solo_de_seccion_sin_desplegar(self):
        r = rev.analizar(tema({"layout/theme.liquid": LAYOUT + "<script src=\"{{ 'map.js' | asset_url }}\"></script>"}))
        self.assertEqual(len(r["errores"]), 1)
        self.assertIn("assets/map.js", r["errores"][0])
        self.assertIn("mapa", r["errores"][0])

    def test_snippet_del_layout_pide_archivo_de_snippet_sin_desplegar(self):
        extra = "{{ 'tarjeta.css' | asset_url | stylesheet_tag }}"
        r = rev.analizar(tema({"snippets/head-preload.liquid": extra}))
        self.assertTrue(any("assets/tarjeta.css" in e for e in r["errores"]))

    def test_archivo_que_tambien_usa_una_desplegada_no_es_error(self):
        r = rev.analizar(tema({
            "layout/theme.liquid": LAYOUT + "{{ 'map.js' | asset_url }}",
            "sections/hero.liquid": "{{ 'map.js' | asset_url }}",
        }))
        self.assertEqual(r["errores"], [])

    def test_compartido_aceptado_en_la_base_no_es_error(self):
        raiz = tema({"layout/theme.liquid": LAYOUT + "{{ 'map.js' | asset_url }}"})
        base = {"comunes": ["app.css", "app.js", "fuente.woff2", "header.css", "map.js"],
                "compartidos_aceptados": ["map.js"]}
        r = rev.analizar(raiz, base)
        self.assertEqual(r["errores"], [])
        self.assertEqual(r["avisos"], [])

    def test_archivo_comun_nuevo_es_aviso(self):
        raiz = tema({"layout/theme.liquid": LAYOUT + "{{ 'nuevo.css' | asset_url }}"})
        r = rev.analizar(raiz, {"comunes": ["app.css", "app.js", "fuente.woff2", "header.css"]})
        self.assertEqual(r["errores"], [])
        self.assertEqual(len(r["avisos"]), 1)
        self.assertIn("assets/nuevo.css", r["avisos"][0])

    def test_archivo_comun_nuevo_con_nombre_de_seccion_sin_desplegar_es_error(self):
        raiz = tema({
            "layout/theme.liquid": LAYOUT + "{{ 'mapa-estilos.min.css' | asset_url }}",
            "sections/mapa.liquid": "<div></div>",
        })
        r = rev.analizar(raiz, {"comunes": ["app.css", "app.js", "fuente.woff2", "header.css"]})
        self.assertEqual(len(r["errores"]), 1)
        self.assertIn("mapa", r["errores"][0])

    def test_sin_base_no_hay_avisos_de_nuevos(self):
        r = rev.analizar(tema({"layout/theme.liquid": LAYOUT + "{{ 'nuevo.css' | asset_url }}"}))
        self.assertEqual(r["avisos"], [])

    def test_referencia_dentro_del_schema_no_cuenta(self):
        r = rev.analizar(tema({"layout/theme.liquid": LAYOUT + "{% schema %}{{ 'map.js' | asset_url }}{% endschema %}"}))
        self.assertEqual(r["errores"], [])


def correr(args):
    """Llama a la linea de comandos sin ensuciar la salida de las pruebas."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return rev.main(args)


class GruposDelLayout(unittest.TestCase):
    ENCABEZADO = "{{ 'header.css' | asset_url | stylesheet_tag }}<script src=\"{{ 'map.js' | asset_url }}\"></script>"

    def test_encabezado_que_pide_archivo_de_seccion_sin_desplegar_es_error(self):
        r = rev.analizar(tema({"sections/header.liquid": self.ENCABEZADO}))
        self.assertIn("map.js", r["comunes"])
        self.assertEqual(r["compartidos"], ["map.js"])
        self.assertEqual(len(r["errores"]), 1)
        self.assertIn("assets/map.js", r["errores"][0])

    def test_archivo_nuevo_en_el_encabezado_se_compara_con_la_base(self):
        base = {"comunes": ["app.css", "app.js", "fuente.woff2", "header.css"]}
        r = rev.analizar(tema({"sections/header.liquid": "{{ 'header.css' | asset_url }}{{ 'otro.js' | asset_url }}"}), base)
        self.assertEqual(r["errores"], [])
        self.assertEqual(len(r["avisos"]), 1)
        self.assertIn("assets/otro.js", r["avisos"][0])

    def test_seccion_deshabilitada_en_el_grupo_no_cuenta(self):
        grupo = json.dumps({"sections": {"h": {"type": "header"}, "m": {"type": "mapa", "disabled": True}}})
        r = rev.analizar(tema({"sections/header-group.json": grupo}))
        self.assertEqual(r["en_todas_las_paginas"], ["header"])
        self.assertNotIn("map.js", r["comunes"])


class Lectura(unittest.TestCase):
    def test_render_en_una_linea_de_liquid_se_sigue(self):
        r = rev.analizar(tema({"layout/theme.liquid": LAYOUT + "{% liquid render 'tarjeta' %}"}))
        self.assertIn("tarjeta.css", r["comunes"])

    def test_seccion_nombrada_solo_en_un_comentario_no_cuenta_como_pedida(self):
        r = rev.analizar(tema({"snippets/boton.liquid": "{% comment %} section: 'mapa' {% endcomment %}<a></a>"}))
        self.assertEqual(r["pedidas_por_nombre"], [])
        self.assertEqual(r["sin_desplegar"], ["mapa"])

    def test_archivo_con_marca_bom_se_lee(self):
        plantilla = "\ufeff" + json.dumps({"sections": {"a": {"type": "hero"}}, "order": ["a"]})
        r = rev.analizar(tema({"templates/index.json": plantilla}))
        self.assertEqual(r["desplegadas"], ["header", "hero"])
        self.assertEqual(r["avisos"], [])


class LineaDeComandos(unittest.TestCase):
    def test_salida_y_base(self):
        raiz = tema({})
        base = os.path.join(raiz, "base.json")
        self.assertEqual(correr([raiz, "--base", base, "--actualizar-base"]), 0)
        with open(base, encoding="utf-8") as f:
            guardada = json.load(f)
        self.assertEqual(guardada["comunes"], ["app.css", "app.js", "fuente.woff2", "header.css"])
        self.assertEqual(correr([raiz, "--base", base]), 0)
        with open(os.path.join(raiz, "layout", "theme.liquid"), "a", encoding="utf-8") as f:
            f.write("{{ 'map.js' | asset_url }}")
        self.assertEqual(correr([raiz, "--base", base]), 1)

    def test_estricto_falla_con_avisos(self):
        raiz = tema({"sections/hero.liquid": "{% javascript %}x{% endjavascript %}"})
        self.assertEqual(correr([raiz, "--base", os.path.join(raiz, "no-hay.json")]), 0)
        self.assertEqual(correr([raiz, "--base", os.path.join(raiz, "no-hay.json"), "--estricto"]), 1)

    def test_carpeta_que_no_es_tema(self):
        self.assertEqual(correr([tempfile.mkdtemp(prefix="sq-vacio-")]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
