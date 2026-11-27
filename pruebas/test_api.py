"""Pruebas de extremo a extremo: levantan la API real y le hacen peticiones HTTP."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from cafe.reglas import Gestor
from cafe.servidor import DATOS, crear_servidor

AHORA = datetime(2026, 11, 26, 9, 0)  # jueves


class PruebasApi(unittest.TestCase):
    def setUp(self):
        self.ahora = AHORA
        pedidos = json.loads(DATOS.read_text(encoding="utf-8"))
        self.servidor = crear_servidor(Gestor(pedidos, lambda: self.ahora), puerto=0)
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.servidor.server_address[1]}"

    def tearDown(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    def pedir(self, ruta, datos=None, crudo=None, clave=None):
        cuerpo = crudo if crudo is not None else (
            json.dumps(datos).encode("utf-8") if datos is not None else None)
        peticion = urllib.request.Request(self.base + ruta, data=cuerpo,
                                          method="GET" if cuerpo is None else "POST")
        if clave:
            peticion.add_header("Idempotency-Key", clave)
        try:
            with urllib.request.urlopen(peticion, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def cambio(self, pedido="PED-001", cantidad=450, entrega="2026-12-10T08:00", **extra):
        return {"pedido_id": pedido, "producto": "Café pergamino", "cantidad": cantidad,
                "fecha_entrega": entrega, "motivo": "Ajuste de demanda", **extra}

    def cantidad_actual(self, pedido="PED-001"):
        return self.pedir(f"/pedidos/{pedido}")[1]["pedido"]["cantidad"]

    # ----- Los tres casos que exige la guía -----
    def test_1_caso_valido(self):
        estado, r = self.pedir("/cambios", self.cambio())
        self.assertEqual(estado, 201)
        self.assertEqual(r["cambio"]["estado"], "pendiente_respuesta")
        self.assertFalse(r["cambio"]["urgente"])
        self.assertEqual(r["cambio"]["canal"], "correo")
        self.assertEqual(r["cambio"]["responder_antes_de"], "2026-11-30T09:00")  # 2 días hábiles
        self.assertEqual(r["pedido"]["cantidad"], 500)  # no cambia sin aceptación
        self.assertIn("R1", [x["id"] for x in r["reglas_aplicadas"]])
        self.assertTrue(r["solicitud_id"])

    def test_2_entrada_invalida(self):
        sin_motivo = self.cambio()
        del sin_motivo["motivo"]
        casos = [self.cambio(cantidad=-5), self.cambio(cantidad="450"), self.cambio(cantidad=True),
                 sin_motivo, self.cambio(entrega="10/12/2026"), self.cambio(otro=1),
                 self.cambio(entrega="2026-11-01T08:00"), [1, 2]]
        for datos in casos:
            with self.subTest(datos=datos):
                estado, r = self.pedir("/cambios", datos)
                self.assertEqual(estado, 400)
                self.assertEqual(r["error"]["codigo"], "entrada_invalida")
                self.assertTrue(r["solicitud_id"])
        estado, _ = self.pedir("/cambios", crudo=b"{no es json")
        self.assertEqual(estado, 400)
        self.assertEqual(self.pedir("/pedidos/PED-001")[1]["cambios"], [])

    def test_3_conflicto_limite_de_cambios(self):
        for cantidad in (450, 460):
            self.assertEqual(self.pedir("/cambios", self.cambio(cantidad=cantidad))[0], 201)
        estado, r = self.pedir("/cambios", self.cambio(cantidad=470))
        self.assertEqual(estado, 409)
        self.assertEqual(r["error"]["codigo"], "limite_de_cambios")
        self.assertEqual(r["error"]["regla"], "R7")
        self.assertEqual(self.cantidad_actual(), 500)

    # ----- Reglas adicionales -----
    def test_urgente_tiene_12_horas(self):
        _, r = self.pedir("/cambios", self.cambio("PED-002", 250, "2026-11-27T14:00"))
        self.assertTrue(r["cambio"]["urgente"])
        self.assertEqual(r["cambio"]["responder_antes_de"], "2026-11-26T21:00")

    def test_aceptar_actualiza_el_pedido(self):
        _, r = self.pedir("/cambios", self.cambio())
        ruta = f"/cambios/{r['cambio']['id']}/respuesta"
        self.assertEqual(self.pedir(ruta, {"decision": "aceptar"})[0], 200)
        self.assertEqual(self.cantidad_actual(), 450)
        self.assertEqual(self.pedir(ruta, {"decision": "rechazar"})[0], 409)

    def test_rechazar_conserva_el_pedido(self):
        _, r = self.pedir("/cambios", self.cambio())
        self.pedir(f"/cambios/{r['cambio']['id']}/respuesta", {"decision": "rechazar"})
        self.assertEqual(self.cantidad_actual(), 500)

    def test_sin_respuesta_conserva_el_pedido(self):
        _, r = self.pedir("/cambios", self.cambio())
        self.ahora = AHORA + timedelta(days=5)
        estado, error = self.pedir(f"/cambios/{r['cambio']['id']}/respuesta", {"decision": "aceptar"})
        self.assertEqual((estado, error["error"]["regla"]), (409, "R4"))
        self.assertEqual(self.cantidad_actual(), 500)

    def test_revision_bloquea_hasta_que_compras_resuelve(self):
        _, r = self.pedir("/cambios", self.cambio())
        cambio = r["cambio"]["id"]
        self.pedir(f"/cambios/{cambio}/respuesta",
                   {"decision": "pedir_revision", "comentario": "No tengo capacidad"})
        estado, error = self.pedir("/cambios", self.cambio(cantidad=470))
        self.assertEqual((estado, error["error"]["codigo"]), (409, "pedido_en_revision"))
        estado, r = self.pedir(f"/cambios/{cambio}/resolucion",
                               {"responsable": "Compras", "nota": "Se mantiene el pedido"})
        self.assertEqual(r["cambio"]["estado"], "cerrado_sin_cambio")
        self.assertEqual(self.cantidad_actual(), 500)
        self.assertEqual(self.pedir("/cambios", self.cambio(cantidad=470))[0], 201)

    def test_cambio_reemplazado_no_se_puede_aceptar(self):
        _, primero = self.pedir("/cambios", self.cambio(cantidad=450))
        self.pedir("/cambios", self.cambio(cantidad=460))
        estado, r = self.pedir(f"/cambios/{primero['cambio']['id']}/respuesta", {"decision": "aceptar"})
        self.assertEqual((estado, r["error"]["regla"]), (409, "R8"))
        self.assertEqual(self.cantidad_actual(), 500)

    def test_reintento_no_duplica(self):
        _, a = self.pedir("/cambios", self.cambio(), clave="abc")
        _, b = self.pedir("/cambios", self.cambio(), clave="abc")
        self.assertEqual(a["cambio"]["id"], b["cambio"]["id"])
        self.assertEqual(len(self.pedir("/pedidos/PED-001")[1]["cambios"]), 1)
        estado, r = self.pedir("/cambios", self.cambio(cantidad=470), clave="abc")
        self.assertEqual((estado, r["error"]["regla"]), (409, "R9"))

    def test_pedido_inexistente(self):
        self.assertEqual(self.pedir("/cambios", self.cambio("PED-999"))[0], 404)


if __name__ == "__main__":
    unittest.main()
