"""WebKit (Safari) dentro de Docker, para cuando Windows no deja abrirlo (Rai, 2026-12-10).

En el servidor, Smart App Control bloquea libwebp.dll del WebKit de Playwright (no esta firmada) y los 4 perfiles
de Safari no abren. En vez de apagar esa proteccion, se levanta la imagen oficial de Playwright (Linux) con
`playwright run-server` y la suite se conecta a ella: el resto de los perfiles sigue corriendo en Windows.

Requisito: Docker Desktop abierto. La imagen se descarga y se completa sola la primera vez (~2 GB) y su version es
la misma que la del paquete playwright instalado (el cliente y el servidor deben coincidir).

Cuidados (revision 2026-12-10): cada corrida usa su propio contenedor y un puerto libre solo en 127.0.0.1; el
contenedor se baja al salir pase lo que pase (atexit) y vive a lo mas 3 h (`timeout` dentro del contenedor);
cada llamada a docker tiene tope de tiempo.
"""
import atexit
import importlib.metadata
import os
import socket
import subprocess
import time

VIDA_MAX = "3h"
_levantados = []


def _docker(args, tope, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=tope, **kw)


def _version():
    return importlib.metadata.version("playwright")


def imagen():
    """Imagen oficial (trae los navegadores, pero no el paquete playwright de Python)."""
    return f"mcr.microsoft.com/playwright/python:v{_version()}-noble"


def imagen_local():
    """Imagen oficial + el paquete playwright de la misma version, para `run-server`. Se construye una vez."""
    nombre = f"sq-playwright-server:{_version()}"
    if _docker(["image", "inspect", nombre], 60).returncode != 0:
        dockerfile = (f"FROM {imagen()}\n"
                      f"RUN pip install --no-cache-dir --break-system-packages playwright=={_version()}\n")
        _docker(["build", "-t", nombre, "-"], 3600, input=dockerfile, check=True)
    return nombre


def _puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _corriendo(nombre):
    return bool(_docker(["ps", "-q", "--filter", f"name=^{nombre}$"], 30).stdout.strip())


def _log(nombre):
    r = _docker(["logs", nombre], 30)
    return r.stdout + r.stderr


def levantar(espera_s=180):
    """Arranca un contenedor propio de esta corrida y espera a que el servidor escuche. Devuelve el ws endpoint.
    No basta con que el puerto acepte conexiones: el reenvio de Docker las acepta antes de que el servidor este
    arriba, por eso se espera el aviso "Listening on" del log."""
    nombre, puerto = f"sq-webkit-pruebas-{os.getpid()}", _puerto_libre()
    _levantados.append(nombre)
    try:
        _docker(["run", "-d", "--rm", "--name", nombre, "-p", f"127.0.0.1:{puerto}:{puerto}", "--init",
                 "--ipc=host", "--user", "pwuser", imagen_local(), "timeout", VIDA_MAX,
                 "python3", "-m", "playwright", "run-server", "--port", str(puerto), "--host", "0.0.0.0"],
                120, check=True)
        fin = time.time() + espera_s
        while "Listening on" not in _log(nombre):
            if time.time() > fin or not _corriendo(nombre):
                raise RuntimeError(f"el servidor de WebKit en Docker no arranco: {_log(nombre)[-300:]}")
            time.sleep(1)
    except Exception:
        bajar()
        raise
    return f"ws://127.0.0.1:{puerto}/"


def bajar():
    """Baja los contenedores que levanto esta corrida (y solo esos)."""
    while _levantados:
        try:
            _docker(["rm", "-f", _levantados.pop()], 60)
        except Exception:
            pass


atexit.register(bajar)
