# Alerta de no tarja por contratista y tractorista (#206)

## Qué hace

La alerta de las 08:00 (#197) avisa al grupo del campo cuando el día anterior no tiene ninguna tarja. Si un contratista registró y otro no, hoy no avisa nada.

Con **Aviso por contratista** prendido en Utilidades → Alertas (apagado por defecto):

1. Si el campo no tiene tarjas ese día, sale el mismo mensaje de siempre (el texto guardado en la pantalla).
2. Si el campo sí tiene tarjas, se avisa cuando un contratista o un tractorista tenía tarjas en alguno de los 3 días anteriores y ese día no tiene. Es la misma regla del calendario del dashboard (PR #205). Un tractorista se cuenta por persona (`trabajador`); un contratista, por empresa (`contratista`). Cualquier estado cuenta.
3. Si todos los que venían trabajando registraron, no se envía nada.
4. Un solo mensaje por grupo cada mañana. El lunes, por ejemplo, el sábado y el domingo van juntos.

```
Alerta tarjas registro. El jueves 10 de diciembre de 2026 en Zúñiga no hay tarjas de:
• SERVICIOS LOS ROBLES
• Pedro Rojas (tractorista)

Tenían tarjas en los 3 días anteriores. Por favor registrar la tarja.
```

No muestra montos y no es Costo Empresa.

Con el interruptor apagado nada cambia: las 08:00 siguen avisando solo cuando el campo completo no tiene tarjas.

## Base

`sql/intranet/10_alerta_tarjas_contratista.sql` agrega `intranet.alerta.por_contratista BOOLEAN NOT NULL DEFAULT FALSE`. No toca tablas de AppSheet. Cada día enviado sigue dejando su fila en `intranet.alerta_envio`, todas con el mismo texto cuando van juntas.

## Fuera de este trabajo

- La aprobación diaria por WhatsApp (APROBADO, bloqueo en AppSheet, recordatorio, escalamiento, nota del cierre). Se sacó el 14/12/2026 a pedido del usuario.
- Silenciar un contratista desde el WhatsApp (el silencio del calendario vive en el navegador).
- Domingos y feriados: siguen dependiendo de los días marcados por campo.
