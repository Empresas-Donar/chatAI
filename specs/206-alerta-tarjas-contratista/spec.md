# Tag {contratista} en la alerta de tarjas (#206)

## Qué hace

La alerta de las 08:00 (#197) avisa al grupo del campo cuando el día anterior no tiene ninguna tarja. El mensaje guardado en Utilidades → Alertas ya usa `{fecha}` y `{campo}`. Este cambio agrega `{contratista}`. No hay columna nueva: la opción es el mensaje. El interruptor **Listado de contratistas** de esa pantalla solo agrega `{contratista}` al final del texto (activado) o lo saca (apagado); se guarda con Guardar. Si se escribe el tag a mano, el interruptor se ve activado.

```
Alerta tarjas registro. El {fecha} en {campo} no hay tarjas de:
{contratista}
```

`{contratista}` es quien tuvo tarjas en alguno de los 3 días anteriores y ese día no, uno por línea. Un contratista se cuenta por empresa (`contratista`) y un tractorista por persona (`trabajador`), por ejemplo `• Pedro Rojas (tractorista)`. Cualquier estado de la tarja cuenta. Es la misma regla del calendario del dashboard (PR #205).

| Mensaje guardado | Campo con tarjas | Campo sin tarjas |
|---|---|---|
| Sin `{contratista}` | No se envía (como hoy) | Se envía (como hoy) |
| Con `{contratista}`, alguien falta | Se envía con la lista | Se envía con la lista |
| Con `{contratista}`, nadie falta | No se envía | Se envía; el tag dice `• Todo el campo` |

Con el tag, un grupo recibe un solo mensaje por mañana. El lunes, por ejemplo, el sábado y el domingo van juntos.

```
Alerta tarjas registro. El jueves 10 de diciembre de 2026 en Zúñiga no hay tarjas de:
• SERVICIOS LOS ROBLES
• Pedro Rojas (tractorista)
```

## Vista previa y Enviar prueba

Las dos muestran el texto con el tag ya reemplazado con los datos reales de ayer del primer campo. Si ese día nadie falta en ese campo, la prueba dice `• (nadie falta ese día: al grupo no se le envía)`.

## Base

No hay SQL nueva. Cada día enviado deja su fila en `intranet.alerta_envio`, todas con el mismo texto cuando van juntas. No muestra montos y no es Costo Empresa.

## Fuera de este trabajo

- La aprobación diaria por WhatsApp. Se sacó el 14/12/2026 a pedido del usuario.
- Domingos y feriados: siguen dependiendo de los días marcados por campo.
