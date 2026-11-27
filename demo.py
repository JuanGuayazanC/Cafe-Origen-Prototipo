"""Demostración contra el servidor en marcha: python demo.py valido|invalido|conflicto"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("CAFE_URL", "http://127.0.0.1:8000")


def enviar(datos):
    peticion = urllib.request.Request(
        f"{BASE}/cambios", data=json.dumps(datos).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    print("\n>>> POST /cambios")
    print(json.dumps(datos, ensure_ascii=False, indent=2))
    try:
        with urllib.request.urlopen(peticion, timeout=10) as respuesta:
            estado, cuerpo = respuesta.status, respuesta.read()
    except urllib.error.HTTPError as error:
        estado, cuerpo = error.code, error.read()
    except urllib.error.URLError:
        sys.exit("No hay servidor. Ejecute primero: python -m cafe.servidor --ahora 2026-11-26T09:00")
    print(f"<<< HTTP {estado}")
    print(cuerpo.decode("utf-8"))


def cambio(pedido, cantidad, producto="Café pergamino", entrega="2026-12-10T08:00"):
    return {"pedido_id": pedido, "producto": producto, "cantidad": cantidad,
            "fecha_entrega": entrega, "motivo": "Ajuste de demanda"}


def main():
    caso = sys.argv[1] if len(sys.argv) > 1 else ""
    if caso == "valido":
        enviar(cambio("PED-001", 450))
    elif caso == "invalido":
        enviar(cambio("PED-001", -5))
    elif caso == "conflicto":
        for cantidad in (210, 220, 230):  # el tercero supera el límite
            enviar(cambio("PED-003", cantidad, "Café verde", "2026-12-15T08:00"))
    else:
        sys.exit("Uso: python demo.py valido|invalido|conflicto")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
