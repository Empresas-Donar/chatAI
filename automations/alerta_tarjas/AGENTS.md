# Alerta tarjas registro

Este trabajo no es parte de ChatAI. Vive solo en `automations/alerta_tarjas/`.

## Qué hace

Todos los días a las 08:00, hora de Chile, revisa cada campo activo. Si ese día era de trabajo y en `appsheet.tarjas_pagos` no hay ninguna tarja, manda un WhatsApp al grupo del campo.

El domingo no se envía nada. El lunes revisa el sábado y el domingo, y ahí sale el aviso del sábado. KONTROLAG no trabaja sábado ni domingo, así que el lunes tampoco le escribe por esos días.

No es Costo Empresa. No usa 1,45 ni 1,50. Cualquier estado de la tarja cuenta: basta una fila.

## Frontera

- No importa `chatai`, `core` ni `tarjas_empresa`.
- No usa `appsheet.tarjas_usuarios` y no busca un jefe de campo.
- No lee columnas de contraseña.
- No abre BigQuery.
- Postgres: `intranet.campos`, `intranet.alerta`, `intranet.alerta_envio` y la lectura de `appsheet.tarjas_campo` / `appsheet.tarjas_pagos`.
- Dependencias solo en `requirements.txt` de esta carpeta. No van a `chatai/requirements.txt`.
- No se copia en `chatai/Dockerfile`. `deploy.yml` ignora `automations/**`.
- `WHAPI_TOKEN` es un secreto de entorno. No va al git. La URL también se lee del entorno (`WHAPI_URL`).

## Idioma

El código de este paquete va solo en inglés: funciones, clases, variables, comentarios y logs. `motivo`, `enviado` y `grupo` no son nombres de variable; en código son `reason`, `sent` y `group_id`. La SQL sigue citando la columna en español (`"motivo"`, `"enviado"`).

Sigue en español el texto del WhatsApp, los nombres de columnas (`mensaje`, `grupo_prueba_id`) y este archivo. El comando viejo `prueba` sigue funcionando; el nombre en código es `trial`.

## Comandos

Desde esta carpeta:

```bash
python -m alerta_tarjas run
python -m alerta_tarjas trial
```

- `run` es el cron. Usa la hora de `America/Santiago`. Si `intranet.alerta.activo` está apagado, no envía. Solo escribe al grupo del campo cuando ayer fue día de trabajo y no hay tarjas. Una segunda corrida el mismo día no vuelve a enviar.
- `trial` manda un solo mensaje al grupo de prueba (Alerta Fallos Automatizacion). No lee ni escribe a los grupos de Talagante, Isla de Maipo, Zúñiga ni KONTROLAG. Si Whapi no responde 2xx, termina con error y no marca `enviado`. `prueba` hace lo mismo.

## Horario

Cloud Scheduler `0 8 * * *` en `America/Santiago` llama al Cloud Run Job `alerta-tarjas-registro` en `southamerica-west1`. Lo administra la configuración gcloud `donar` (`gestion@empresasdonar.cl`), igual que `harvest-quality-hourly`. GitHub no crea ni actualiza ese horario. `deploy_job.sh` solo despliega el Cloud Run Job. Si el scheduler no existe, el deploy del job no falla por eso.

## Trazabilidad

`sql/intranet/05_alerta_tarjas.sql`.

| Tabla | Rol |
|---|---|
| `intranet.campos` | Días y grupo de WhatsApp. El nombre se lee de `tarjas_campo` |
| `intranet.alerta` | Una fila, `alerta-tarjas-registro`. La hora queda en `08:00` |
| `intranet.alerta_envio` | Un insert por campo y corrida. No se actualiza la fila anterior |

Motivos: `con_registro`, `enviado`, `sin_grupo`, `dia_apagado`, `prueba`, `error`.

Antes de enviar se busca una fila de esa alerta, campo y fecha con `enviado` verdadero. Si existe, no se envía de nuevo. Un día apagado o un día con tarjas puede insertar otra fila en cada corrida.

`revisado_en` es hora de pared de America/Santiago, sin zona. No es UTC.
