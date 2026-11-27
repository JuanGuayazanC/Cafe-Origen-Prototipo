"""Reglas de negocio para proponer y responder cambios de pedido.

No usa IA: cada resultado sale de una regla identificada (R1 a R9).
El estado vive en memoria y se reinicia al apagar el servidor.
"""
import copy
import json
import threading
import uuid
from datetime import datetime, timedelta

# Supuestos del piloto: no salen del expediente y se pueden ajustar.
HORAS_URGENTE = 48
DIAS_HABILES_RESPUESTA = 2
HORAS_RESPUESTA_URGENTE = 12
MAXIMO_CAMBIOS = 2
CANTIDAD_MAXIMA = 100_000

REGLAS = {
    "R1": "El cambio se notifica de inmediato por el mismo medio del pedido.",
    "R2": f"Si faltan menos de {HORAS_URGENTE} horas para la entrega, el cambio es urgente "
          "y el productor decide.",
    "R3": f"Plazo de respuesta: {DIAS_HABILES_RESPUESTA} días hábiles (lunes a viernes); "
          f"si es urgente, {HORAS_RESPUESTA_URGENTE} horas, sin pasar de la entrega.",
    "R4": "Sin respuesta dentro del plazo, sigue el pedido anterior.",
    "R5": "El productor puede aceptar, rechazar o pedir revisión.",
    "R6": "En revisión, el pedido no cambia hasta que una persona de compras resuelva.",
    "R7": f"Máximo {MAXIMO_CAMBIOS} cambios por pedido.",
    "R8": "Un cambio nuevo reemplaza al pendiente; solo se responde un cambio pendiente.",
    "R9": "La misma clave de idempotencia no crea ni cuenta dos veces un cambio.",
}

DECISIONES = {"aceptar": "aceptado", "rechazar": "rechazado", "pedir_revision": "en_revision"}
FORMATO_FECHA = "%Y-%m-%dT%H:%M"


class ErrorNegocio(Exception):
    def __init__(self, estado_http, codigo, mensaje, regla=None):
        super().__init__(mensaje)
        self.estado_http = estado_http
        self.codigo = codigo
        self.mensaje = mensaje
        self.regla = regla


def invalido(mensaje):
    return ErrorNegocio(400, "entrada_invalida", mensaje)


def exigir_campos(datos, obligatorios, opcionales=()):
    if not isinstance(datos, dict):
        raise invalido("El cuerpo debe ser un objeto JSON.")
    faltan = [c for c in obligatorios if c not in datos]
    if faltan:
        raise invalido(f"Faltan campos obligatorios: {', '.join(faltan)}.")
    sobran = sorted(set(datos) - set(obligatorios) - set(opcionales))
    if sobran:
        raise invalido(f"Campos no reconocidos: {', '.join(sobran)}.")


def exigir_texto(datos, campo):
    valor = datos[campo]
    if not isinstance(valor, str) or not valor.strip() or len(valor) > 200:
        raise invalido(f"'{campo}' debe ser un texto de 1 a 200 caracteres.")
    return valor.strip()


def leer_fecha(texto, campo="fecha_entrega"):
    try:
        return datetime.strptime(texto, FORMATO_FECHA)
    except (TypeError, ValueError):
        raise invalido(f"'{campo}' debe tener el formato AAAA-MM-DDTHH:MM.") from None


def escribir_fecha(fecha):
    return fecha.strftime(FORMATO_FECHA)


def sumar_dias_habiles(inicio, dias):
    fecha = inicio
    while dias > 0:
        fecha += timedelta(days=1)
        if fecha.weekday() < 5:
            dias -= 1
    return fecha


class Gestor:
    def __init__(self, pedidos, reloj=datetime.now):
        self._pedidos = {p["id"]: copy.deepcopy(p) for p in pedidos}
        self._cambios = {}
        self._claves = {}
        self._reloj = reloj
        self._candado = threading.RLock()

    # ---------- Consultas ----------
    def consultar_pedido(self, pedido_id):
        with self._candado:
            self._vencer()
            pedido = self._buscar_pedido(pedido_id)
            cambios = [c for c in self._cambios.values() if c["pedido_id"] == pedido_id]
            return copy.deepcopy({"pedido": pedido, "cambios": cambios})

    def consultar_cambio(self, cambio_id):
        with self._candado:
            self._vencer()
            cambio = self._buscar_cambio(cambio_id)
            return self._resultado(cambio, [], f"Estado actual: {cambio['estado']}.")

    # ---------- Acciones ----------
    def proponer(self, datos, clave=None):
        exigir_campos(datos, ("pedido_id", "producto", "cantidad", "fecha_entrega", "motivo"))
        pedido_id = exigir_texto(datos, "pedido_id")
        producto = exigir_texto(datos, "producto")
        motivo = exigir_texto(datos, "motivo")
        cantidad = datos["cantidad"]
        if type(cantidad) is not int or not 0 < cantidad <= CANTIDAD_MAXIMA:
            raise invalido(f"'cantidad' debe ser un entero entre 1 y {CANTIDAD_MAXIMA}.")
        nueva_entrega = leer_fecha(datos["fecha_entrega"])
        huella = json.dumps(datos, sort_keys=True, ensure_ascii=False)

        with self._candado:
            self._vencer()
            if clave and clave in self._claves:
                huella_previa, cambio_id = self._claves[clave]
                if huella_previa != huella:
                    raise ErrorNegocio(409, "clave_reutilizada",
                                       "La clave de idempotencia ya se usó con otros datos.", "R9")
                return self._resultado(self._cambios[cambio_id], ["R9"],
                                       "Solicitud repetida: se devuelve el cambio ya creado.")

            pedido = self._buscar_pedido(pedido_id)
            ahora = self._reloj()
            entrega_actual = leer_fecha(pedido["fecha_entrega"])
            if entrega_actual <= ahora:
                raise ErrorNegocio(409, "pedido_vencido",
                                   "La fecha de entrega del pedido ya pasó.")
            previos = [c for c in self._cambios.values() if c["pedido_id"] == pedido_id]
            if any(c["estado"] == "en_revision" for c in previos):
                raise ErrorNegocio(409, "pedido_en_revision",
                                   "Hay un cambio en revisión. Compras debe resolverlo primero.", "R6")
            if len(previos) >= MAXIMO_CAMBIOS:
                raise ErrorNegocio(409, "limite_de_cambios",
                                   f"El pedido {pedido_id} ya tuvo {MAXIMO_CAMBIOS} cambios. "
                                   "No se permiten más.", "R7")
            if nueva_entrega <= ahora:
                raise invalido("'fecha_entrega' debe ser posterior al momento actual.")
            nuevo = {"producto": producto, "cantidad": cantidad,
                     "fecha_entrega": escribir_fecha(nueva_entrega)}
            if all(pedido[campo] == valor for campo, valor in nuevo.items()):
                raise invalido("La propuesta es igual al pedido actual.")

            entrega_cercana = min(entrega_actual, nueva_entrega)
            urgente = entrega_cercana - ahora < timedelta(hours=HORAS_URGENTE)
            if urgente:
                limite = min(ahora + timedelta(hours=HORAS_RESPUESTA_URGENTE), entrega_cercana)
            else:
                limite = min(sumar_dias_habiles(ahora, DIAS_HABILES_RESPUESTA), entrega_cercana)

            aplicadas = ["R1", "R3", "R7"] + (["R2"] if urgente else [])
            for anterior in previos:
                if anterior["estado"] == "pendiente_respuesta":
                    anterior["estado"] = "reemplazado"
                    aplicadas.append("R8")

            cambio = {
                "id": f"CAM-{uuid.uuid4().hex[:8]}",
                "pedido_id": pedido_id,
                "numero": len(previos) + 1,
                "propuesta": nuevo,
                "motivo": motivo,
                "estado": "pendiente_respuesta",
                "urgente": urgente,
                "canal": pedido["medio"],
                "creado": escribir_fecha(ahora),
                "responder_antes_de": escribir_fecha(limite),
            }
            self._cambios[cambio["id"]] = cambio
            if clave:
                self._claves[clave] = (huella, cambio["id"])
            texto = (f"Cambio {cambio['numero']} de {MAXIMO_CAMBIOS} enviado por {cambio['canal']}"
                     f"{' como URGENTE' if urgente else ''}. El pedido no cambia hasta que "
                     "el productor acepte.")
            return self._resultado(cambio, aplicadas, texto)

    def responder(self, cambio_id, datos):
        exigir_campos(datos, ("decision",), ("comentario",))
        decision = datos["decision"]
        if not isinstance(decision, str) or decision not in DECISIONES:
            raise invalido(f"'decision' debe ser una de: {', '.join(DECISIONES)}.")
        comentario = exigir_texto(datos, "comentario") if "comentario" in datos else None

        with self._candado:
            self._vencer()
            cambio = self._buscar_cambio(cambio_id)
            if cambio["estado"] != "pendiente_respuesta":
                regla = "R4" if cambio["estado"] == "sin_respuesta" else "R8"
                raise ErrorNegocio(409, "cambio_no_pendiente",
                                   f"El cambio está '{cambio['estado']}' y ya no admite respuesta.",
                                   regla)
            cambio["estado"] = DECISIONES[decision]
            cambio["comentario_productor"] = comentario
            aplicadas = ["R5"]
            if decision == "aceptar":
                self._pedidos[cambio["pedido_id"]].update(cambio["propuesta"])
                texto = "El productor aceptó: el pedido se actualizó."
            elif decision == "rechazar":
                texto = "El productor rechazó: sigue el pedido anterior."
            else:
                aplicadas.append("R6")
                texto = "Se pidió revisión: el pedido no cambia hasta que compras resuelva."
            return self._resultado(cambio, aplicadas, texto)

    def resolver(self, cambio_id, datos):
        exigir_campos(datos, ("responsable", "nota"))
        responsable = exigir_texto(datos, "responsable")
        nota = exigir_texto(datos, "nota")
        with self._candado:
            self._vencer()
            cambio = self._buscar_cambio(cambio_id)
            if cambio["estado"] != "en_revision":
                raise ErrorNegocio(409, "cambio_no_en_revision",
                                   f"El cambio está '{cambio['estado']}', no en revisión.", "R6")
            cambio.update(estado="cerrado_sin_cambio", resuelto_por=responsable, nota_compras=nota)
            return self._resultado(cambio, ["R6"],
                                   "Revisión cerrada por compras: sigue el pedido anterior.")

    # ---------- Apoyo ----------
    def _vencer(self):
        ahora = self._reloj()
        for cambio in self._cambios.values():
            if (cambio["estado"] == "pendiente_respuesta"
                    and ahora >= leer_fecha(cambio["responder_antes_de"], "responder_antes_de")):
                cambio["estado"] = "sin_respuesta"

    def _buscar_pedido(self, pedido_id):
        if pedido_id not in self._pedidos:
            raise ErrorNegocio(404, "pedido_no_existe", f"No existe el pedido {pedido_id}.")
        return self._pedidos[pedido_id]

    def _buscar_cambio(self, cambio_id):
        if cambio_id not in self._cambios:
            raise ErrorNegocio(404, "cambio_no_existe", f"No existe el cambio {cambio_id}.")
        return self._cambios[cambio_id]

    def _resultado(self, cambio, reglas, explicacion):
        return copy.deepcopy({
            "cambio": cambio,
            "pedido": self._pedidos[cambio["pedido_id"]],
            "reglas_aplicadas": [{"id": r, "descripcion": REGLAS[r]} for r in reglas],
            "explicacion": explicacion,
        })
