# Alerta tarjas registro

Leé `AGENTS.md`. Este paquete no es parte de ChatAI.

No importa `chatai`, `core` ni `tarjas_empresa`. No usa 1,45 ni 1,50. No lee `tarjas_usuarios` ni contraseñas. El token de Whapi sale de `WHAPI_TOKEN` y no se escribe en el repositorio.

`python -m alerta_tarjas run` es el cron de las 08:00 hora de Chile. `python -m alerta_tarjas prueba` manda un solo mensaje al grupo de prueba y nunca a los cuatro grupos de campo.

El Cloud Scheduler `0 8 * * *` `America/Santiago` no lo crea GitHub. `deploy_job.sh` solo despliega el Cloud Run Job.
