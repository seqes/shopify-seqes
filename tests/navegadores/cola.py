"""Cola de la suite con archivos locales (utm.Utm): una prueba a la vez; si falla con 429 no concluye y se repite al final
(hasta 4 intentos). Uso: python tests/navegadores/cola.py <carpeta_salida> perfil:prueba [perfil:prueba ...]"""
import json, sys, time
from pathlib import Path
R = Path(__file__).resolve().parent; sys.path.insert(0, str(R))
import utm
from pruebas import perfiles
from playwright.sync_api import sync_playwright
S = Path(sys.argv.pop(1)); sal = S / "suite"; sal.mkdir(parents=True, exist_ok=True)
PAUSA, PAUSA_FRENO = 360, 900

def una(nombre, t):
    with sync_playwright() as p:
        _, motor, lanzar, opts = next(x for x in perfiles(p) if x[0] == nombre)
        nav = motor.launch(**lanzar)
        ctx = nav.new_context(**opts, service_workers="block"); pag = ctx.new_page(); err = []
        pag.on("pageerror", lambda e: err.append(str(e)[:200]))
        pr = utm.Utm(nombre, pag, sal, None); pr.preparar(ctx)
        try: getattr(pr, "carrito_prueba" if t == "carrito" else t)()
        except Exception as e: pr.fallas.append(f"{type(e).__name__}: {str(e)[:200]!r}")
        pr.fallas += [e for e in err if "sq" in e.lower()]
        nav.close()
    return pr

cola = [x.split(":") for x in sys.argv[1:]]; intentos = {}
while cola:
    nombre, t = cola.pop(0); k = f"{nombre}:{t}"; intentos[k] = intentos.get(k, 0) + 1
    try:
        pr = una(nombre, t); fallas, http = pr.fallas, pr.http
    except Exception as e:
        fallas, http = [f"no corrio: {str(e)[:200]!r}"], []
    n = sum(h[3] == 429 for h in http)
    estado = "OK" if not fallas else "FRENADO" if n else "FALLA"
    with open(S / "cola_http.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"k": k, "intento": intentos[k], "estado": estado, "fallas": fallas, "http": http}, ensure_ascii=False) + "\n")
    print(f"{time.strftime('%H:%M')} {k} {estado} 429={n} intento={intentos[k]} {' | '.join(fallas)[:300]}", flush=True)
    if estado == "FRENADO":
        if intentos[k] < 4: cola.append([nombre, t])
        else: print(f"AGOTADO {k}", flush=True)
    if cola: time.sleep(PAUSA_FRENO if n else PAUSA)
print("TODO_LISTO", flush=True)
