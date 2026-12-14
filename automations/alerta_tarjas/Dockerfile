FROM python:3.12-slim-bookworm

WORKDIR /app

COPY automations/alerta_tarjas/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY automations/alerta_tarjas/alerta_tarjas ./alerta_tarjas
COPY sql/intranet/05_alerta_tarjas.sql sql/intranet/06_alerta_mensaje.sql sql/intranet/07_alerta_envio_unico.sql sql/intranet/08_alerta_campos.sql sql/intranet/10_alerta_tarjas_contratista.sql ./sql/intranet/

ENV TZ=America/Santiago
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "alerta_tarjas", "run"]
