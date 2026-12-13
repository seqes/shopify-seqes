"""Atributos del pedido (Rai, 2026-12-12): el carro lleva solo los cinco UTM de la visita en que se compra, y los
codigos por cantidad siguen cambiando solos sin dejar _sq_codigos en el pedido.

Corre contra la tienda publicada, pero con sq-attribution.liquid y sq-ofertas.js de esta copia (se reemplazan en el
navegador): sirve antes de subir nada. No crea pedidos: corta la entrada al pago y vacia el carro.

Uso: python tests/navegadores/utm.py [--perfiles chrome-pc,firefox-pc]
"""
import argparse
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import webkit_docker  # noqa: E402
from pruebas import CREMA, TIENDA, Prueba, perfiles  # noqa: E402

RAIZ = Path(__file__).resolve().parents[2]
OFERTAS = (RAIZ / "assets/sq-ofertas.js").read_text(encoding="utf-8")
SNIPPET = (RAIZ / "snippets/sq-attribution.liquid").read_text(encoding="utf-8").split("<script>", 1)[1].split("</script>")[0]
PUBLICADO = re.compile(r"<script>(?:(?!</script>).)*?NO_REFERENTES(?:(?!</script>).)*?</script>", re.S)
# Shopify frena (429) por visitas acumuladas: todo seguido, el freno caia siempre en el caso 7 (2026-12-12).
PAUSA_CASOS_MS = 360000
DIRECTA = {"utm_source": "(direct)", "utm_medium": "(none)"}
ANUNCIO = {"utm_source": "ig", "utm_medium": "paid", "utm_campaign": "111", "utm_content": "222", "utm_term": "333"}
URL_ANUNCIO = CREMA + "?" + "&".join(f"{k}={v}" for k, v in ANUNCIO.items())


class Utm(Prueba):
    def url(self, ruta):  # sin preview_theme_id: es la tienda publicada con los archivos locales
        return TIENDA + ruta

    def preparar(self, ctx):
        # Status HTTP de la tienda: separa el freno 429 de Shopify de una falla del tema (Rai, 2026-12-12).
        self.http = []

        def anotar(r):
            ruta = r.url.split("seqes.cl", 1)[-1].split("?")[0]
            if r.url.startswith(TIENDA) and (r.status >= 400 or "/cart" in ruta and r.request.resource_type == "fetch"):
                self.http.append((time.strftime("%H:%M:%S"), r.request.method, ruta[:60], r.status))

        ctx.on("response", anotar)
        ctx.on("requestfailed", lambda q: self.http.append(
            (time.strftime("%H:%M:%S"), q.method, q.url.split("seqes.cl", 1)[-1].split("?")[0][:60], q.failure))
            if q.url.startswith(TIENDA) and "/cart" in q.url else None)

        def pagina(route):
            if route.request.resource_type != "document":
                return route.fallback()
            r = route.fetch()
            html = r.text()
            n = re.search(r"CART_ITEMS = (\d+)", html)
            local = SNIPPET.replace("{{ cart.item_count | default: 0 }}", n.group(1) if n else "0")
            assert "{{" not in local, "queda Liquid sin resolver en el snippet"
            nuevo, veces = PUBLICADO.subn(lambda _: f"<script>{local}</script>", html)
            if route.request.frame.parent_frame is None:  # los iframes de pixeles no traen el snippet
                self.reemplazos = veces
            route.fulfill(response=r, body=nuevo)

        ctx.route(re.compile(r"^https://seqes\.cl/(?!checkout|cdn)"), pagina)
        ctx.route(re.compile(r"sq-ofertas\.js"), lambda r: r.fulfill(body=OFERTAS, content_type="text/javascript"))
        ctx.route(re.compile(r"^https://seqes\.cl/checkout"), lambda r: r.fulfill(body="<p>pago cortado</p>", content_type="text/html"))

    def carro(self):
        return self.con_reintento(lambda: self.pag.evaluate("() => fetch('/cart.js').then(r => r.json())"))

    def atributos(self, clave, esperado):
        a = self.carro()["attributes"]
        propios = {k: v for k, v in a.items() if k.startswith(("utm_", "_sq", "__sq"))}
        self.res[clave + "_todos"] = a
        self.chequear(clave, propios == esperado, propios)

    def codigos_de(self, clave, n, mapa):
        e = self.estado_carrito()
        ok = [m for m in mapa if n >= m]
        esp = [mapa[max(ok)]] if ok else []
        self.chequear(clave, e["unidades"] == n and e["codigos"] == esp, e)

    def vencer_visita(self):
        self.pag.evaluate("() => { const s = JSON.parse(localStorage.sq_utm); s.visto -= 31 * 60000;"
                          " localStorage.sq_utm = JSON.stringify(s); }")

    def visibilidad(self, estado):
        self.pag.evaluate("(e) => { Object.defineProperty(document, 'visibilityState', {value: e, configurable: true});"
                          " document.dispatchEvent(new Event('visibilitychange')); }", estado)

    def correr(self):
        self.ir(CREMA)
        self.chequear("snippet_local_cargado", self.reemplazos == 1, self.reemplazos)
        crudo = self.pag.evaluate("() => (document.querySelector('[data-sq-codigos]') || {dataset: {}}).dataset.sqCodigos || ''")
        mapa = {int(x.split(":")[0]): x.split(":", 1)[1].upper() for x in crudo.split(",") if ":" in x}
        self.chequear("ficha_con_codigos", bool(mapa), crudo)
        # 1. Entra directo y agrega.
        self.agregar(2, False)
        self.atributos("directa", DIRECTA)
        self.codigos_de("codigo_2", 2, mapa)
        # 2. Llega por un anuncio con el carro armado, sigue navegando; despues vuelve directo en otra visita.
        self.ir(URL_ANUNCIO)
        self.atributos("anuncio", ANUNCIO)
        self.ir("/cart")
        self.atributos("anuncio_misma_visita", ANUNCIO)
        self.cantidad_en_carrito(3)
        self.codigos_de("codigo_3", 3, mapa)
        # Salir de la pagina anota la actividad: se vence desde otra pagina del mismo dominio que no corre el snippet.
        self.pag.goto(TIENDA + "/checkout")
        self.vencer_visita()
        self.ir("/cart")
        self.atributos("directa_otra_visita", DIRECTA)
        # 2b. Pestana de un anuncio olvidada de fondo: al volver es otra visita, directa, sin recargar la pagina.
        self.ir(URL_ANUNCIO)
        self.atributos("pestana_antes", ANUNCIO)
        self.visibilidad("hidden")
        self.visibilidad("visible")
        self.pag.wait_for_timeout(2000)
        self.atributos("pestana_vuelta_rapida", ANUNCIO)
        self.visibilidad("hidden")
        self.vencer_visita()
        self.visibilidad("visible")
        self.pag.wait_for_timeout(2000)
        self.atributos("pestana_olvidada", DIRECTA)
        # 3. "?" de mas en los parametros del anuncio.
        self.ir(URL_ANUNCIO.replace("?", "??"))
        self.atributos("anuncio_signo_de_mas", ANUNCIO)
        # 3b. La URL real de los anuncios de Meta: "?" codificado y un utm_source repetido al final (gana el primero).
        self.ir(URL_ANUNCIO.replace("?", "?%3F") + "&utm_source=facebook")
        self.atributos("anuncio_signo_codificado", ANUNCIO)
        # 3c. Pestana recargada (descartada en el celular) con la URL del anuncio tras vencer la visita: directa.
        # Al recargar, el "hidden" de la descarga renueva la hora de la visita: se vence despues de ese aviso.
        self.vencer_visita()
        self.pag.evaluate("() => document.addEventListener('visibilitychange', () => { if (document.visibilityState"
                          " === 'hidden') { const s = JSON.parse(localStorage.sq_utm); s.visto -= 31 * 60000;"
                          " localStorage.sq_utm = JSON.stringify(s); } })")
        self.pag.reload(wait_until="load")
        self.pag.wait_for_timeout(2500)
        self.atributos("recarga_visita_vencida", DIRECTA)
        # 4. Vista previa del administrador de Meta: no es una fuente.
        self.pag.goto(TIENDA + "/checkout")
        self.vencer_visita()
        self.pag.goto(self.url(CREMA + "?fbclid=fbclid"), referer="https://adsmanager.facebook.com/", wait_until="load")
        self.pag.wait_for_timeout(2500)
        self.chequear("referente_simulado", "adsmanager" in self.pag.evaluate("() => document.referrer"))
        self.atributos("vista_previa_meta", DIRECTA)
        # 5. Carro de la version anterior: se limpia, y el codigo sigue cambiando con el mapa que traia.
        self.pag.evaluate("""() => fetch('/cart/update.js', {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({attributes: {__sq_first: 'x', __sq_last: 'x', __sq_ga_cid: '1', __sq_ga_sid: '1',
            _sq_codigos: JSON.parse(localStorage.sq_codigos) && JSON.stringify(JSON.parse(localStorage.sq_codigos).mapa)}})})
          .then(() => { localStorage.removeItem('sq_codigos'); localStorage.removeItem('sq_utm_sync'); })""")
        self.ir("/cart")
        self.cantidad_en_carrito(2)
        self.codigos_de("codigo_carro_anterior", 2, mapa)
        self.atributos("carro_anterior_limpio", DIRECTA)
        # 6. "Comprar ahora" llegando por un anuncio, con 2 en el carro: una sola linea y los cinco UTM.
        self.ir(URL_ANUNCIO)
        # La ficha de la crema lo tiene apagado: se agrega uno con las clases de Shopify.
        self.pag.evaluate("""() => { const f = document.getElementById(document.querySelector('sq-ofertas').dataset.form);
          f.insertAdjacentHTML('beforeend', '<div class="shopify-payment-button"><button type="button" '
            + 'class="shopify-payment-button__button shopify-payment-button__button--unbranded">Comprar ahora</button></div>'); }""")
        boton = self.pag.locator(".shopify-payment-button__button--unbranded").last
        boton.scroll_into_view_if_needed()
        boton.click()
        self.pag.wait_for_url(re.compile("/checkout"), timeout=30000)
        c = self.carro()
        self.chequear("comprar_ahora_una_linea", len(c["items"]) == 1 and not any(
            k.startswith("_utm") for k in (c["items"][0]["properties"] or {})),
            [(i["quantity"], i["properties"]) for i in c["items"]])
        self.atributos("comprar_ahora", ANUNCIO)
        n = sum(i["quantity"] for i in c["items"])
        self.chequear("comprar_ahora_suma", n >= 3, n)
        self.codigos_de("codigo_comprar_ahora", n, mapa)

    def correr_sin_storage(self):
        # 7. Navegador que no deja guardar: el mapa vuelve al atributo, los codigos cambian y no hay updates de mas.
        self.ir(CREMA)
        mapa = {int(x.split(":")[0]): x.split(":", 1)[1].upper() for x in self.pag.evaluate(
            "() => document.querySelector('[data-sq-codigos]').dataset.sqCodigos").split(",") if ":" in x}
        self.vaciar()
        self.pag.evaluate("() => localStorage.clear()")
        self.pag.add_init_script("Storage.prototype.setItem = () => { throw new Error('bloqueado'); };")
        updates = []
        self.pag.on("request", lambda r: updates.append(r.url) if "/cart/update" in r.url else None)
        self.ir(CREMA)
        self.agregar(2, False)
        self.codigos_de("sin_storage_codigo_2", 2, mapa)
        self.ir("/cart")
        self.cantidad_en_carrito(3)
        self.codigos_de("sin_storage_codigo_3", 3, mapa)
        self.chequear("sin_storage_mapa_en_atributo", bool(self.carro()["attributes"].get("_sq_codigos")))
        self.chequear("sin_storage_updates", len(updates) <= 8, len(updates))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--perfiles", default="chrome-pc,firefox-pc")
    ap.add_argument("--casos", default="utm,sin-storage", help="utm (1 a 6), sin-storage (7)")
    a = ap.parse_args()
    mal = 0
    ws = None
    with sync_playwright() as p:
        for nombre, motor, lanzar, opts in perfiles(p):
            if nombre not in a.perfiles.split(","):
                continue
            try:
                nav = motor.launch(**lanzar)
                nav.new_page().close()
            except Exception:
                if motor is not p.webkit:
                    raise
                ws = ws or webkit_docker.levantar()  # igual que pruebas.py: WebKit no siempre abre en Windows
                nav = motor.connect(ws)
            ctx = nav.new_context(**opts, service_workers="block")
            pag = ctx.new_page()
            errores = []
            pag.on("pageerror", lambda e: errores.append(str(e)[:200]))
            pr = Utm(nombre, pag, None, None)
            pr.preparar(ctx)
            try:
                if "utm" in a.casos.split(","):
                    pr.correr()
                if "sin-storage" in a.casos.split(","):
                    if "utm" in a.casos.split(","):
                        pag.wait_for_timeout(PAUSA_CASOS_MS)
                    pr.correr_sin_storage()
            except Exception as e:
                pr.fallas.append(f"{type(e).__name__}: {str(e)[:300]}")
            finally:
                try:
                    pr.vaciar()
                except Exception:
                    pass
                nav.close()
            pr.fallas += [f"error_js: {e}" for e in errores if "sq" in e.lower()]
            for k, v in pr.res.items():
                print(f"  {k}: {v}")
            print("  http: " + " | ".join(" ".join(map(str, h)) for h in pr.http))
            frenos = sum(h[3] == 429 for h in pr.http)
            print(f"  respuestas_429: {frenos}")
            print(f"{nombre}: {'OK' if not pr.fallas else 'FALLA ' + ' | '.join(pr.fallas)}", flush=True)
            mal += bool(pr.fallas)
    if ws:
        webkit_docker.bajar()
    return 1 if mal else 0


if __name__ == "__main__":
    sys.exit(main())
