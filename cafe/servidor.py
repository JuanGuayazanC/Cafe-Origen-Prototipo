"""API HTTP del prototipo (solo biblioteca estándar de Python)."""
import argparse
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cafe.reglas import FORMATO_FECHA, ErrorNegocio, Gestor, invalido

DATOS = Path(__file__).resolve().parent.parent / "datos" / "pedidos.json"
TAMANO_MAXIMO = 10_000
registro = logging.getLogger("cafe")

RUTAS = [
    ("GET", r"/salud", lambda g, m, d, c: {"estado": "ok"}, 200),
    ("GET", r"/pedidos/([\w-]+)", lambda g, m, d, c: g.consultar_pedido(m[1]), 200),
    ("GET", r"/cambios/([\w-]+)", lambda g, m, d, c: g.consultar_cambio(m[1]), 200),
    ("POST", r"/cambios", lambda g, m, d, c: g.proponer(d, c), 201),
    ("POST", r"/cambios/([\w-]+)/respuesta", lambda g, m, d, c: g.responder(m[1], d), 200),
    ("POST", r"/cambios/([\w-]+)/resolucion", lambda g, m, d, c: g.resolver(m[1], d), 200),
]


def crear_servidor(gestor, puerto=8000, anfitrion="127.0.0.1"):
    class Manejador(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            self._atender("GET")

        def do_POST(self):
            self._atender("POST")

        def _atender(self, metodo):
            inicio = time.perf_counter()
            solicitud = self.solicitud_id = str(uuid.uuid4())
            ruta = self.path.split("?")[0]
            try:
                estado, cuerpo = self._despachar(metodo, ruta)
            except ErrorNegocio as e:
                estado = e.estado_http
                cuerpo = {"error": {"codigo": e.codigo, "mensaje": e.mensaje, "regla": e.regla}}
            except Exception:
                registro.exception("solicitud=%s fallo interno", solicitud)
                estado = 500
                cuerpo = {"error": {"codigo": "error_interno",
                                    "mensaje": "Error interno. Consulte el registro.", "regla": None}}
            self._enviar(estado, {"solicitud_id": solicitud, **cuerpo})
            codigo = cuerpo.get("error", {}).get("codigo", "-")
            registro.info("solicitud=%s metodo=%s ruta=%s estado=%s error=%s ms=%.1f", solicitud,
                          metodo, ruta, estado, codigo, (time.perf_counter() - inicio) * 1000)

        def _despachar(self, metodo, ruta):
            for verbo, patron, accion, estado_ok in RUTAS:
                coincidencia = re.fullmatch(patron, ruta)
                if verbo == metodo and coincidencia:
                    datos = self._leer_json() if metodo == "POST" else None
                    clave = self.headers.get("Idempotency-Key")
                    return estado_ok, accion(gestor, coincidencia, datos, clave)
            raise ErrorNegocio(404, "ruta_no_existe", f"No existe {metodo} {ruta}.")

        def _leer_json(self):
            try:
                tamano = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise invalido("Falta el encabezado Content-Length.") from None
            if not 0 < tamano <= TAMANO_MAXIMO:
                raise invalido(f"El cuerpo debe tener entre 1 y {TAMANO_MAXIMO} bytes.")
            try:
                return json.loads(self.rfile.read(tamano).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                raise invalido("El cuerpo no es un JSON válido en UTF-8.") from None

        def _enviar(self, estado, cuerpo):
            contenido = json.dumps(cuerpo, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(estado)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(contenido)))
            self.send_header("X-Solicitud-Id", self.solicitud_id)
            self.end_headers()
            self.wfile.write(contenido)

        def log_message(self, formato, *args):
            pass  # El registro propio ya incluye el identificador de solicitud.

    return Servidor((anfitrion, puerto), Manejador)


class Servidor(ThreadingHTTPServer):
    # En Windows, reutilizar la dirección deja arrancar dos servidores en el mismo puerto.
    allow_reuse_address = os.name != "nt"


def main():
    parser = argparse.ArgumentParser(description="API de cambios de pedido de Café Origen")
    parser.add_argument("--puerto", type=int, default=8000)
    parser.add_argument("--ahora", help="Fija el reloj (AAAA-MM-DDTHH:MM) para demos reproducibles")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    reloj = datetime.now
    if args.ahora:
        fijo = datetime.strptime(args.ahora, FORMATO_FECHA)
        reloj = lambda: fijo

    pedidos = json.loads(DATOS.read_text(encoding="utf-8"))
    servidor = crear_servidor(Gestor(pedidos, reloj), args.puerto)
    registro.info("Escuchando en http://127.0.0.1:%s (Ctrl+C para salir)", args.puerto)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        registro.info("Servidor detenido")
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()
