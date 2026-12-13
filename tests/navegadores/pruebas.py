"""Pruebas obligatorias del tema en navegadores y dispositivos (regla de Rai, 2026-12-03): nada del tema
se publica sin pasar estas pruebas en los 8 perfiles.

Perfiles: Chrome (Windows), Edge (Windows), Firefox (Windows), Safari en Mac (WebKit), iPhone 14, iPhone SE,
iPad (WebKit) y Android (Chrome, Pixel 7). WebKit es el motor de Safari, no un iPhone real: lo que dependa de
iOS (barra de Safari, fuentes del sistema, ahorro de energia) se mira ademas en un telefono.

Que se prueba (sobre la vista previa de un tema, por defecto el Borrador):
  home     sellos animados de "Texto con iconos": 4 sellos, la animacion parte al llegar, caja del icono igual
           que sin animacion (80 px en xlarge), a mitad se dibuja, al final queda la imagen.
  crema    ficha de la crema: selector 1/2/3 (cantidad en el formulario, cuota), medios de pago, cuotas,
           "lleva tambien", sellos; sin desborde horizontal.
  shampoo  ficha del shampoo: sellos.
  carrito  1) 2 unidades con el selector -> 2 en el carrito. 2) "lleva tambien" marcado + 1 unidad -> crema
           y complemento (propiedad _sq_bundle). 3) se saca la crema -> al abrir el carrito el guardian saca el
           complemento. El carrito de la vista previa no crea pedidos; se vacia al terminar.
  formato  todos los montos visibles (ficha y carrito) usan el mismo formato: punto de miles y sin decimales
           ($24.990). Falla si aparece "$24,990" o decimales.
Cada perfil guarda capturas en la carpeta de salida y un resumen.json; la salida termina con una tabla.

Requisitos: Python con playwright (pip install playwright) y los navegadores:
  python -m playwright install webkit firefox   (Chrome y Edge se usan los instalados en Windows)
Solo la pagina modificada (Rai, 2026-12-10): por defecto corren solo las pruebas de las paginas que tocan los
archivos cambiados respecto de origin/main (seleccion.py sigue cada archivo hasta sus plantillas). Si el cambio
toca layout/, config/ o locales/ corre todo. Las plantillas sin prueba propia se listan para mirarlas a mano.
--todo corre todas; --solo elige a mano; --cambios <ref> compara con otra rama.

Uso:
  python tests/navegadores/pruebas.py <carpeta_salida> [--tema 166978781441] [--cambios origin/main]
         [--solo home,crema,... | --todo] [--perfiles chrome-pc,safari-iphone,...]
"""
import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seleccion  # noqa: E402
import webkit_docker  # noqa: E402

TIENDA = "https://seqes.cl"
CREMA = "/products/crema-corporal"
SHAMPOO = "/products/jabon-y-shampoo-para-bebe-hidratante"
PLANTILLA_CREMA = Path(__file__).resolve().parents[2] / "templates" / "product.crema-corporal-bebe.json"


def complemento_activo():
    """El bloque "lleva tambien" (sq_bundle) de la ficha de la crema, encendido o no en la plantilla. Apagado desde
    2026-12-11 (Rai: no se vende el champu todavia); al encenderlo en el editor las pruebas vuelven a exigirlo."""
    d = json.loads(re.sub(r"^\s*/\*.*?\*/", "", PLANTILLA_CREMA.read_text(encoding="utf-8"), flags=re.S))
    return any(b.get("type") == "sq_bundle" and not b.get("disabled")
               for sec in d["sections"].values() for b in sec.get("blocks", {}).values())


PRUEBAS = ["home", "crema", "shampoo", "carrito", "codigos", "formato"]
PAUSA_MS = 10000  # entre paginas, para no gatillar el freno de robots de Shopify (429)
PAUSA_PERFIL_S = 60  # entre perfiles
# Chrome sin ventana se anuncia como "HeadlessChrome", y eso ayuda a que Shopify lo frene: se usa el nombre normal.
UA_CHROME_PC = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36")


def perfiles(p):
    d = p.devices
    return [
        ("chrome-pc", p.chromium, {"channel": "chrome"}, {"viewport": {"width": 1440, "height": 900},
                                                           "user_agent": UA_CHROME_PC}),
        ("edge-pc", p.chromium, {"channel": "msedge"}, {"viewport": {"width": 1366, "height": 768},
                                                         "user_agent": UA_CHROME_PC + " Edg/131.0.0.0"}),
        ("firefox-pc", p.firefox, {}, {"viewport": {"width": 1440, "height": 900}}),
        ("safari-mac", p.webkit, {}, {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 2,
                                      "user_agent": d["Desktop Safari"]["user_agent"]}),
        ("safari-iphone", p.webkit, {}, dict(d["iPhone 14"])),
        ("safari-iphone-se", p.webkit, {}, dict(d["iPhone SE"])),
        ("safari-ipad", p.webkit, {}, dict(d["iPad (gen 7)"])),
        ("chrome-android", p.chromium, {"channel": "chrome"}, dict(d["Pixel 7"])),
    ]


class Prueba:
    def __init__(self, nombre, pag, sal, tema):
        self.nombre, self.pag, self.sal, self.tema = nombre, pag, sal, tema
        self.res = {}
        self.fallas = []

    def url(self, ruta):
        return f"{TIENDA}{ruta}{'&' if '?' in ruta else '?'}preview_theme_id={self.tema}"

    def ir(self, ruta):
        """Abre una pagina de la vista previa. Shopify frena a los robots con un 429 ("Just a moment...") si se
        cargan muchas paginas seguidas: se espera y se reintenta, y entre paginas hay una pausa."""
        for intento in range(5):
            self.pag.wait_for_timeout(PAUSA_MS)
            r = self.pag.goto(self.url(ruta), wait_until="load", timeout=90000)
            frenado = (r and r.status == 429) or "Just a moment" in (self.pag.title() or "")
            if not frenado:
                self.pag.wait_for_timeout(2500)
                return
            self.res.setdefault("frenos_429", 0)
            self.res["frenos_429"] += 1
            self.pag.wait_for_timeout(90000 * (intento + 1))
        raise RuntimeError(f"Shopify frena las visitas (429) en {ruta}: se reintento 5 veces")

    def foto(self, cosa, sufijo):
        try:
            cosa.screenshot(path=str(self.sal / f"{self.nombre}_{sufijo}.png"))
        except Exception as e:  # una captura que falla no tumba la prueba
            self.res[f"captura_{sufijo}"] = str(e).splitlines()[0]

    def chequear(self, clave, ok, detalle=None):
        self.res[clave] = detalle if detalle is not None else ok
        if not ok:
            self.fallas.append(clave if detalle is None else f"{clave}: {detalle}")

    def desborde(self):
        return self.pag.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")

    def carrito(self):
        # Mismo reintento que estado_carrito: el freno 429 de Shopify devolvia HTML y botaba la prueba (2026-12-05).
        return self.con_reintento(lambda: self.pag.evaluate(
            "() => fetch('/cart.js').then(r => r.json()).then(c => c.items.map(i => "
            "({t: i.product_title, q: i.quantity, p: i.properties || {}})))"))

    def vaciar(self):
        self.pag.evaluate("() => fetch('/cart/clear.js', {method: 'POST'})")
        self.pag.wait_for_timeout(500)

    # --- pruebas ---
    def home(self):
        self.ir("/")
        lista = self.pag.locator(".text-with-icons__inner.sq-sellos").first
        self.chequear("home_hay_sellos", lista.count() == 1)
        if not lista.count():
            return
        self.chequear("home_4_sellos", lista.locator(".sq-sello").count() == 4, lista.locator(".sq-sello").count())
        lista.scroll_into_view_if_needed()
        try:
            self.pag.wait_for_function("() => document.querySelector('.text-with-icons__inner.sq-visible')", timeout=10000)
            parte = True
        except Exception:
            parte = False
        self.chequear("home_animacion_parte", parte)
        self.pag.wait_for_timeout(450)
        self.foto(lista, "home_mitad")
        cajas = self.pag.evaluate("() => [...document.querySelectorAll('.text-with-icons__icon')].map(i => {"
                                  "const a = i.getBoundingClientRect(), b = i.querySelector('.sq-sello').getBoundingClientRect();"
                                  "return [Math.round(a.width), Math.round(a.height), Math.round(b.width), Math.round(b.height)]; })")
        self.chequear("home_caja_icono", all(c[0] == c[2] and c[1] == c[3] for c in cajas), cajas)
        estilo = self.pag.evaluate("() => getComputedStyle(document.querySelector('.text-with-icons .sq-sello__trazo path')).strokeDasharray")
        self.chequear("home_trazo_con_guion", estilo not in ("none", ""), estilo)
        self.pag.wait_for_timeout(2500)
        self.foto(lista, "home_final")
        self.chequear("home_sin_desborde", self.desborde() <= 0, self.desborde())

    def crema(self):
        self.ir(CREMA)
        of = self.pag.locator("sq-ofertas").first
        self.chequear("crema_selector", of.count() == 1)
        if not of.count():
            return
        self.chequear("crema_sin_desborde", self.desborde() <= 0, self.desborde())
        estado = """() => { const of = document.querySelector('sq-ofertas'), id = of.dataset.form;
          const q = document.querySelector('input[name="quantity"][form="' + id + '"], #' + id + ' input[name="quantity"]');
          const c = document.querySelector('[data-sq-cuota]');
          return {cantidad: q && q.value, sel: (of.querySelector('.sq-of__opt.is-selected input') || {}).value,
                  cuota: c && c.textContent.trim()}; }"""
        pasos = {}
        of.scroll_into_view_if_needed()
        for n in ("2", "3", "1"):
            of.locator(f'input[type=radio][value="{n}"]').locator("xpath=ancestor::*[contains(@class,'sq-of__opt')][1]").click()
            self.pag.wait_for_timeout(300)
            pasos[n] = self.pag.evaluate(estado)
            self.foto(of, f"crema_selector_{n}")
        self.chequear("crema_selector_responde", all(v["cantidad"] == k and v["sel"] == k for k, v in pasos.items()), pasos)
        self.chequear("crema_cuota_cambia", len({v["cuota"] for v in pasos.values()}) == 3, [v["cuota"] for v in pasos.values()])
        # Medios de pago: los logos dentro de su caja, sin salirse.
        med = self.pag.evaluate("""() => { const m = document.querySelector('.sq-medios'); if (!m) return null;
          const r = m.getBoundingClientRect(); const logos = [...m.querySelectorAll('.sq-medios__logo')];
          return {logos: logos.length, cargados: logos.filter(l => { const i = l.tagName === 'IMG' ? l : l.querySelector('img');
                    return !i || (i.complete && i.naturalWidth > 0); }).length,
                  fuera: logos.filter(l => { const b = l.getBoundingClientRect(); return b.right > r.right + 1 || b.left < r.left - 1; }).length}; }""")
        self.chequear("crema_medios_pago", bool(med) and med["logos"] > 0 and med["fuera"] == 0 and med["cargados"] == med["logos"], med)
        if med:
            m = self.pag.locator(".sq-medios").first
            m.scroll_into_view_if_needed()
            self.foto(m, "crema_medios")
        cuo = self.pag.locator(".sq-cuotas").first
        self.chequear("crema_cuotas", cuo.count() == 1 and cuo.is_visible())
        bu = self.pag.locator("sq-bundle").first
        if complemento_activo():
            self.chequear("crema_lleva_tambien", bu.count() == 1 and bu.is_visible())
        else:
            self.chequear("crema_sin_complemento", bu.count() == 0)
        if bu.count():
            bu.scroll_into_view_if_needed()
            self.foto(bu, "crema_lleva_tambien")
        sellos = self.pag.locator(".logo-list__inner.sq-sellos").first
        if sellos.count():
            sellos.scroll_into_view_if_needed()
            self.pag.wait_for_timeout(3000)
            self.foto(sellos, "crema_sellos")
            self.chequear("crema_sellos", sellos.locator(".sq-sello").count() >= 4)
        self.crema_resolucion()
        info = self.pag.locator(".product__info, .product-information, .product-single__meta").first
        self.pag.evaluate("() => window.scrollTo(0, 0)")
        self.foto(self.pag, "crema_pantalla")

    def crema_resolucion(self):
        """Registro ISP: "Ver resolucion" y "Verificar en el ISP" abren su imagen en una ventana sobre la ficha, sin
        navegar ni descargar (el cliente no se va de la pagina); la imagen carga, un toque la agranda y la X cierra
        (Rai, 2026-12-10)."""
        enlaces = self.pag.locator("a[data-sq-it-modal]")
        n = enlaces.count()
        self.chequear("crema_resolucion_enlaces", n == 2, n)
        for i in range(n):
            self.crema_ventana(enlaces.nth(i), f"crema_resolucion_{i + 1}")

    def crema_ventana(self, a, clave):
        url_antes = self.pag.url
        esperada = a.get_attribute("data-sq-it-modal") or ""
        dlg = self.pag.locator("dialog.sq-it-modal").first
        paso = f"{clave}_abre"
        # Un fallo de la ventana (click tapado por la barra fija, caja nula) se anota en su paso y no tumba la
        # prueba de la crema; al salir la ventana queda cerrada para las capturas que siguen.
        try:
            a.scroll_into_view_if_needed(timeout=10000)
            a.click(timeout=10000)
            try:
                dlg.wait_for(state="visible", timeout=5000)
                self.pag.wait_for_function("() => { const i = document.querySelector('.sq-it-modal__img');"
                                           " return i && i.complete && i.naturalWidth > 0; }", timeout=15000)
                carga = True
            except Exception:
                carga = False
            src = self.pag.locator(".sq-it-modal__img").first.get_attribute("src") if carga else None
            ok = carga and self.pag.url == url_antes and src == esperada
            self.chequear(paso, ok, None if ok else {"carga": carga, "url": self.pag.url, "src": src})
            if not carga:
                return
            self.pag.wait_for_timeout(400)
            self.foto(self.pag, clave)
            paso = f"{clave}_zoom"
            img = self.pag.locator(".sq-it-modal__img").first
            caja = img.bounding_box()
            img.click(timeout=10000)
            self.pag.wait_for_timeout(300)
            caja_zoom = img.bounding_box()
            ok = bool(caja and caja_zoom) and caja_zoom["width"] > caja["width"] * 1.5
            self.chequear(paso, ok, [caja and round(caja["width"]), caja_zoom and round(caja_zoom["width"])])
            paso = f"{clave}_cierra"
            self.pag.locator(".sq-it-modal__cerrar").click(timeout=10000)
            self.pag.wait_for_timeout(300)
            self.chequear(paso, not dlg.is_visible() and self.pag.url == url_antes)
        except Exception as e:
            self.chequear(paso, False, str(e).splitlines()[0])
        finally:
            if dlg.count() and dlg.is_visible():
                self.pag.keyboard.press("Escape")

    def shampoo(self):
        self.ir(SHAMPOO)
        sellos = self.pag.locator(".logo-list__inner.sq-sellos").first
        self.chequear("shampoo_sellos", sellos.count() == 1)
        if sellos.count():
            sellos.scroll_into_view_if_needed()
            self.pag.wait_for_timeout(3000)
            self.foto(sellos, "shampoo_sellos")
        self.chequear("shampoo_sin_desborde", self.desborde() <= 0, self.desborde())

    def agregar(self, unidades, con_bundle):
        of = self.pag.locator("sq-ofertas").first
        of.scroll_into_view_if_needed()
        of.locator(f'input[type=radio][value="{unidades}"]').locator("xpath=ancestor::*[contains(@class,'sq-of__opt')][1]").click()
        bu = self.pag.locator("sq-bundle .sq-bu__check").first
        if bu.count():
            if bu.is_checked() != con_bundle:
                self.pag.locator("sq-bundle .sq-of__opt").first.click()
        form = self.pag.evaluate("() => document.querySelector('sq-ofertas').dataset.form")
        boton = self.pag.locator(f"#{form} [type=submit]").first
        boton.scroll_into_view_if_needed()
        boton.click()
        self.pag.wait_for_timeout(4000)

    def carrito_prueba(self):
        self.ir(CREMA)
        self.vaciar()
        self.ir(CREMA)
        self.agregar(2, False)
        c = self.carrito()
        self.chequear("carrito_2_unidades", sum(i["q"] for i in c) == 2 and len(c) == 1, c)
        self.vaciar()
        self.ir(CREMA)
        if not complemento_activo():  # 1 unidad = 1 crema sola
            self.agregar(1, False)
            c = self.carrito()
            self.chequear("carrito_1_unidad", len(c) == 1 and c[0]["q"] == 1 and "_sq_bundle" not in c[0]["p"], c)
            self.ir("/cart")
            self.foto(self.pag, "carrito")
            self.chequear("carrito_sin_desborde", self.desborde() <= 0, self.desborde())
            self.vaciar()
            return
        self.agregar(1, True)
        c = self.carrito()
        principal = [i for i in c if "_sq_bundle" not in i["p"]]
        comp = [i for i in c if "_sq_bundle" in i["p"]]
        self.chequear("carrito_lleva_tambien", len(principal) == 1 and len(comp) == 1 and comp[0]["q"] == 1, c)
        self.ir("/cart")
        self.foto(self.pag, "carrito")
        self.chequear("carrito_sin_desborde", self.desborde() <= 0, self.desborde())
        # Se saca la crema: el guardian del carrito debe sacar el complemento al abrir el carrito.
        self.con_reintento(lambda: self.pag.evaluate("""() => fetch('/cart.js').then(r => r.json()).then(c => {
            const it = c.items.find(i => !(i.properties || {})._sq_bundle);
            return fetch('/cart/change.js', {method: 'POST', headers: {'Content-Type': 'application/json'},
                         body: JSON.stringify({id: it.key, quantity: 0})}); })"""))
        self.ir("/cart")
        self.pag.wait_for_timeout(2500)
        c = self.carrito()
        self.chequear("carrito_guardian_saca_complemento", len(c) == 0, c)
        self.vaciar()

    def estado_carrito(self):
        return self.con_reintento(self._estado_carrito)

    def con_reintento(self, fn):
        """Con reintentos: ante el freno 429, cart.js devuelve HTML en vez de JSON."""
        for intento in range(5):
            try:
                return fn()
            except Exception as e:
                # Cada motor lo dice distinto: Chromium "not valid JSON", Firefox "JSON.parse", WebKit "JSON Parse
                # error" o "expected pattern".
                txt = str(e)
                parseo = any(m in txt for m in ("not valid JSON", "JSON.parse", "JSON Parse", "Unexpected token",
                                                 "Unrecognized token", "expected pattern"))
                if not parseo or intento == 4:
                    raise
                self.res["frenos_429"] = self.res.get("frenos_429", 0) + 1
                # Espera creciente (30, 60, 90, 120 s): en WebKit movil el freno duraba mas de un minuto (2026-12-05).
                self.pag.wait_for_timeout(30000 * (intento + 1))

    def _estado_carrito(self):
        return self.pag.evaluate("() => fetch('/cart.js').then(r => r.json()).then(c => ({"
                                 "codigos: (c.discount_codes || []).filter(d => d.applicable).map(d => d.code.toUpperCase()),"
                                 "unidades: c.items.filter(i => !(i.properties || {})._sq_bundle && !(i.properties || {})._sq_regalo)"
                                 ".reduce((s, i) => s + i.quantity, 0), total: c.total_price / 100}))")

    def cantidad_en_carrito(self, n):
        """Cambia la cantidad de la crema como el cliente: la caja de cantidad de la página del carrito."""
        self.pag.wait_for_timeout(20000)  # pausa entre cambios: seguidos gatillaban el freno 429 de Shopify
        caja = self.pag.locator("#Cart input[type=number]:visible").first  # el carrito trae una para PC y otra para celular
        caja.scroll_into_view_if_needed()
        caja.fill(str(n))
        caja.dispatch_event("change")
        self.pag.wait_for_timeout(6000)  # debounce del tema + change.js + guardián + update.js

    def codigos(self):
        """Niveles vinculados a códigos (Rai, 2026-12-03): con 2 unidades va el código de 2; al subir a 3 en el
        carrito se cambia solo al de 3; al bajar a 1 no queda ninguno. Los totales salen de la ficha."""
        self.ir(CREMA)
        self.vaciar()
        self.ir(CREMA)
        info = self.pag.evaluate("""() => { const of = document.querySelector('sq-ofertas');
          const m = of && of.querySelector('[data-sq-codigos]');
          const tot = {}; of.querySelectorAll('input[type=radio]').forEach(r => tot[r.value] = +r.dataset.total);
          const badge = {}; of.querySelectorAll('.sq-of__opt').forEach(o => { const r = o.querySelector('input');
            const b = o.querySelector('.sq-of__badge'); badge[r.value] = b ? b.textContent.trim() : null; });
          return {mapa: m ? m.dataset.sqCodigos : '', totales: tot, textos: badge}; }""")
        self.res["codigos_ficha"] = info
        niveles = {int(p.split(":")[0]): p.split(":", 1)[1].upper() for p in info["mapa"].split(",") if ":" in p}
        self.chequear("codigos_vinculados", len(niveles) >= 1, info)
        if not niveles:
            return

        def esperado(u):
            ok = [m for m in niveles if u >= m]
            return [niveles[max(ok)]] if ok else []

        self.agregar(2, False)
        e = self.estado_carrito()
        self.chequear("codigos_2_unidades", e["unidades"] == 2 and e["codigos"] == esperado(2)
                      and e["total"] == info["totales"].get("2"), e)
        self.ir("/cart")
        # 4 a 6 (Rai, 2026-12-04): un código por cantidad para que cada crema desde la 4ª cueste lo mismo que la 3ª.
        # El precio de la 3ª sale de las tarjetas (total de 3 - total de 2), no de un % fijo: los % se cambian en
        # Shopify. Tolerancia de 2 pesos por unidad (redondeo). Con 7 queda el código de 6 y solo se revisa el código.
        for n in (3, 4, 5, 6, 7, 1):
            self.cantidad_en_carrito(n)
            e = self.estado_carrito()
            if str(n) in info["totales"]:
                total_ok = e["total"] == info["totales"].get(str(n))
            elif n <= 6:
                t2, t3 = info["totales"]["2"], info["totales"]["3"]
                regla = t3 + (n - 3) * (t3 - t2)
                total_ok = abs(e["total"] - regla) <= 2 * n
                e["total_regla"] = round(regla)
            else:
                total_ok = True
            self.chequear(f"codigos_carrito_{n}", e["unidades"] == n and e["codigos"] == esperado(n) and total_ok, e)
        self.foto(self.pag, "carrito_codigos")
        self.vaciar()

    def formato(self):
        malos = {}
        for ruta in (CREMA, "/cart"):
            if ruta == "/cart":
                self.ir(CREMA)
                self.agregar(2, True)
            self.ir(ruta)
            textos = self.pag.evaluate("() => document.body.innerText")
            montos = re.findall(r"\$\s?\d[\d.,]*", textos)
            mal = sorted({m for m in montos if re.search(r",\d{3}\b", m) or re.search(r"[.,]\d{1,2}$", m)})
            if mal:
                malos[ruta] = mal[:10]
        self.vaciar()
        self.chequear("formato_punto_sin_decimales", not malos, malos or "ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("salida")
    ap.add_argument("--tema", default="166978781441")
    ap.add_argument("--solo", default="", help="pruebas elegidas a mano (sin esto se eligen por los cambios)")
    ap.add_argument("--todo", action="store_true", help="todas las pruebas, sin mirar los cambios")
    ap.add_argument("--cambios", default="origin/main", help="rama contra la que se miran los archivos cambiados")
    ap.add_argument("--perfiles", default="")
    a = ap.parse_args()
    sal = Path(a.salida).resolve()
    sal.mkdir(parents=True, exist_ok=True)
    if a.todo:
        solo = list(PRUEBAS)
    elif a.solo:
        solo = a.solo.split(",")
    else:
        raiz = Path(__file__).resolve().parents[2]
        solo, detalle = seleccion.elegir(raiz, a.cambios, PRUEBAS)
        (sal / "seleccion.json").write_text(json.dumps(detalle, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Cambios respecto de {a.cambios}: plantillas {detalle['plantillas'] or 'ninguna'}", flush=True)
        if detalle["sin_prueba_mirar_a_mano"]:
            print(f"  Sin prueba propia (mirar a mano): {detalle['sin_prueba_mirar_a_mano']}", flush=True)
        if not solo:
            print("Nada que probar en navegadores: los cambios no tocan paginas con prueba.")
            return
    print(f"Pruebas: {','.join(solo)}", flush=True)
    resumen = {}
    ws_webkit = None  # WebKit en Docker, si Windows no lo deja abrir (webkit_docker.py)
    docker_fallo = False
    with sync_playwright() as p:
        for nombre, motor, lanzar, ctx_opts in perfiles(p):
            if a.perfiles and nombre not in a.perfiles.split(","):
                continue
            try:
                if ws_webkit and motor is p.webkit:
                    nav = motor.connect(ws_webkit)
                else:
                    nav = motor.launch(**lanzar)
                    if motor is p.webkit:
                        # En Windows WebKit a veces abre y se cae al crear la primera pagina (libwebp.dll
                        # bloqueada por Smart App Control): se prueba una pagina antes de darlo por bueno.
                        try:
                            nav.new_page().close()
                        except Exception:
                            try:
                                nav.close()
                            except Exception:
                                pass
                            raise
            except Exception as e:
                nav = None
                if motor is p.webkit and not ws_webkit and not docker_fallo:
                    try:
                        print(f"{nombre}: WebKit no abre en Windows; se usa Docker ({webkit_docker.imagen()})", flush=True)
                        ws_webkit = webkit_docker.levantar()
                        nav = motor.connect(ws_webkit)
                    except Exception as e2:
                        docker_fallo = True
                        e = e2
                if nav is None:
                    resumen[nombre] = {"fallas": [f"no se pudo abrir: {str(e).splitlines()[0]}"]}
                    continue
            try:
                ctx = nav.new_context(**ctx_opts)
                pag = ctx.new_page()
            except Exception as e:
                resumen[nombre] = {"fallas": [f"no se pudo abrir: {str(e).splitlines()[0]}"]}
                try:
                    nav.close()
                except Exception:
                    pass
                continue
            errores = []
            pag.on("pageerror", lambda e: errores.append(str(e)[:200]))
            pr = Prueba(nombre, pag, sal, a.tema)
            for t in PRUEBAS:
                if t not in solo:
                    continue
                try:
                    getattr(pr, "carrito_prueba" if t == "carrito" else t)()
                except Exception as e:
                    pr.fallas.append(f"{t}: {type(e).__name__}: {str(e).strip().splitlines()[0][:200] if str(e).strip() else 'sin mensaje'}")
                    pr.res[f"traza_{t}"] = traceback.format_exc()[-1500:]
            # Errores de JS propios del tema (los de apps externas se informan aparte, no fallan).
            propios = [e for e in errores if "sq" in e.lower()]
            pr.res["errores_js"] = errores
            if propios:
                pr.fallas.append(f"errores_js_sq: {propios}")
            resumen[nombre] = {"fallas": pr.fallas, **pr.res}
            for cosa in (ctx, nav):  # si el contenedor de WebKit murio, cerrar falla: no debe tumbar la suite
                try:
                    cosa.close()
                except Exception:
                    pass
            print(f"{nombre}: {'OK' if not pr.fallas else 'FALLA ' + ' | '.join(pr.fallas)}", flush=True)
            # Se escribe despues de cada perfil: si la corrida se corta, queda lo que alcanzo.
            (sal / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            time.sleep(PAUSA_PERFIL_S)
    if ws_webkit:
        webkit_docker.bajar()
    print("\nResumen:", sum(1 for r in resumen.values() if not r["fallas"]), "de", len(resumen), "perfiles sin fallas")


if __name__ == "__main__":
    main()
