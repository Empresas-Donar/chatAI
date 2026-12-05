# Alerta tarjas registro

Leé `AGENTS.md`. Este paquete no es parte de ChatAI.

No importa `chatai`, `core` ni `tarjas_empresa`. No usa 1,45 ni 1,50. No lee `tarjas_usuarios` ni contraseñas. El token de Whapi sale de `WHAPI_TOKEN` y no se escribe en el repositorio.

`python -m alerta_tarjas run` es el cron de las 08:00 hora de Chile. Solo escribe en un día marcado. Si el día siguiente está apagado, el aviso espera al próximo día marcado. `python -m alerta_tarjas trial` manda un solo mensaje al grupo de prueba y nunca a los cuatro grupos de campo. `prueba` sigue aceptado.

El código va solo en inglés, incluidos los nombres: `reason`, `sent`, `group_id`, no `motivo`, `enviado`, `grupo`. El texto del WhatsApp, las columnas citadas en SQL y este archivo siguen en español. No mezclar los dos en un comentario o en un log.

El Cloud Scheduler `0 8 * * *` `America/Santiago` no lo crea GitHub. `deploy_job.sh` solo despliega el Cloud Run Job.
