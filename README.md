# Prototipo Café Origen: cambios de pedido a productores

**Juan Sebastián Guayazán Clavijo · Variación C: Productores**

## Qué hace y qué no hace

Registra un cambio de pedido, lo marca como urgente si corresponde y recoge la respuesta del
productor. El pedido solo cambia si el productor acepta. No usa IA: todo sale de reglas.

No hace: enviar mensajes reales (el medio solo se informa), integrarse con el ERP, autenticar
usuarios ni guardar datos al apagarse.

## Requisitos y dependencias

Python 3.10 o superior. No hay librerías externas ni pasos de instalación. Probado con Python 3.14
en Windows 11.

## Ejecución

Desde la carpeta del repositorio, en una terminal:

```powershell
python -m cafe.servidor --ahora 2026-11-26T09:00
```

En otra terminal:

```powershell
python demo.py valido
```

```powershell
python demo.py invalido
```

```powershell
python demo.py conflicto
```

`--ahora` fija el reloj para que los resultados se repitan con los datos ficticios. Sin esa opción
se usa la hora del equipo. El estado se reinicia al apagar el servidor: reinícielo antes de repetir
la demostración.

## API

| Método y ruta | Entrada | Éxito | Errores |
| --- | --- | --- | --- |
| `GET /salud` | Nada | 200 | |
| `GET /pedidos/{id}` | Nada | 200: pedido y sus cambios | 404 |
| `GET /cambios/{id}` | Nada | 200: estado del cambio | 404 |
| `POST /cambios` | `pedido_id`, `producto`, `cantidad`, `fecha_entrega` (AAAA-MM-DDTHH:MM), `motivo`. Encabezado opcional `Idempotency-Key` | 201 | 400, 404, 409 |
| `POST /cambios/{id}/respuesta` | `decision`: `aceptar`, `rechazar` o `pedir_revision`; `comentario` opcional | 200 | 400, 404, 409 |
| `POST /cambios/{id}/resolucion` | `responsable`, `nota` (cierra una revisión sin cambiar el pedido) | 200 | 400, 404, 409 |

Ejemplo de entrada:

```json
{
  "pedido_id": "PED-001",
  "producto": "Café pergamino",
  "cantidad": 450,
  "fecha_entrega": "2026-12-10T08:00",
  "motivo": "Ajuste de demanda"
}
```

Toda respuesta trae `solicitud_id` (también en el encabezado `X-Solicitud-Id`). Las respuestas
sobre un cambio incluyen `reglas_aplicadas` y `explicacion`. Un error tiene esta forma:

```json
{
  "solicitud_id": "…",
  "error": {"codigo": "limite_de_cambios", "mensaje": "…", "regla": "R7"}
}
```

El registro en consola anota por solicitud: identificador, método, ruta, estado, código de error
y duración en milisegundos.

## Reglas

| Regla | Contenido | Origen |
| --- | --- | --- |
| R1 | Notificación inmediata por el mismo medio del pedido | Estudiante |
| R2 | Menos de 48 horas: urgente y decide el productor | Propuesta de la IA, aprobada |
| R3 | Plazo de 2 días hábiles; 12 horas si es urgente | 2 días: estudiante. 12 horas: IA, aprobada |
| R4 | Sin respuesta, sigue el pedido anterior | Estudiante |
| R5 | Aceptar, rechazar o pedir revisión | Aceptar y rechazar: estudiante. Revisión: variación C |
| R6 | En revisión no hay cambio hasta que compras resuelva | Estado: estudiante. Quién resuelve: IA, aprobada |
| R7 | Máximo 2 cambios por pedido | Límite: estudiante. Cifra: IA, aprobada |
| R8 | Un cambio nuevo reemplaza al pendiente | IA al programar, por revisar |
| R9 | Idempotencia ante reintentos | IA al programar, por revisar |

Supuestos añadidos al programar, por revisar:

- Las 48 horas se miden contra la entrega más cercana entre la actual y la propuesta.
- El plazo de respuesta nunca pasa de la fecha de entrega.
- Los días hábiles son de lunes a viernes, sin festivos.
- Compras cierra una revisión sin cambiar el pedido; si hace falta, propone un cambio nuevo, que
  cuenta para el límite.

Las cifras 48, 2 y 12 y el límite de cambios son supuestos del piloto, no datos del expediente.

## Datos ficticios

`datos/pedidos.json` contiene tres pedidos inventados: PED-001 (con tiempo), PED-002 (urgente con
el reloj de la demostración) y PED-003 (para el límite). No representan datos de la empresa.

## Pruebas

```powershell
python -m unittest -v
```

| Caso | Prueba | Resultado esperado | Resultado obtenido (26/11/2026) |
| --- | --- | --- | --- |
| Válido | `test_1_caso_valido` | 201, pendiente de respuesta, pedido sin cambiar | Pasa |
| Entrada inválida | `test_2_entrada_invalida` | 400 `entrada_invalida`, sin crear cambios | Pasa |
| Conflicto | `test_3_conflicto_limite_de_cambios` | El tercer cambio recibe 409 `limite_de_cambios` | Pasa |

Hay 8 pruebas más (urgencia, aceptación, rechazo, falta de respuesta, revisión, reemplazo,
reintento y pedido inexistente). Total: 11 de 11 pasan.

## Fallas y reintentos

- Si se pierde la respuesta, se reintenta `POST /cambios` con la misma `Idempotency-Key`: no se crea
  ni se cuenta otro cambio.
- Responder un cambio vencido, reemplazado o ya respondido devuelve 409 sin modificar el pedido.
- Un error inesperado devuelve 500 sin detalles internos; el detalle queda en el registro.

## Límites conocidos

Sin autenticación (cualquiera con acceso a la máquina podría responder por un productor), sin
persistencia y sin envío real de notificaciones. El servidor solo escucha en `127.0.0.1`.

## Diseño de despliegue en la nube

Propuesta de la IA, por revisar. No está implementada.

| Pieza | Función |
| --- | --- |
| Puerta de enlace con HTTPS y autenticación | Identifica a compras y a cada productor, y limita solicitudes |
| La API en un contenedor administrado | Aplica las reglas |
| Base de datos relacional | Guarda pedidos, cambios, respuestas y claves de idempotencia, con copias de seguridad |
| Cola con reintentos | Envía la notificación por el medio del pedido sin perderla si el medio falla |
| Registros y alertas | Seguimiento por `solicitud_id`; aviso ante errores y plazos vencidos |

## Uso de IA

El código, las pruebas y este README se generaron con Claude Code (Claude Sonnet 5.5) a partir de
las reglas definidas y aprobadas por el estudiante. El estudiante ejecutó las pruebas y las
demostraciones en su equipo el 26/11/2026 y funcionaron.
