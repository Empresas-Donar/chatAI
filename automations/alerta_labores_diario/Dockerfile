FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libcairo2-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY chatai/requirements.txt /tmp/chatai-requirements.txt
RUN pip install --no-cache-dir -r /tmp/chatai-requirements.txt

COPY chatai/backend /app/chatai/backend
COPY chatai/frontend/static/img/donar_logo.png /app/chatai/frontend/static/img/donar_logo.png
COPY automations/alerta_labores_diario/alerta_labores_diario /app/alerta_labores_diario
COPY sql/intranet/05_alerta_tarjas.sql /app/sql/intranet/05_alerta_tarjas.sql
COPY sql/intranet/06_alerta_mensaje.sql /app/sql/intranet/06_alerta_mensaje.sql
COPY sql/intranet/07_alerta_envio_unico.sql /app/sql/intranet/07_alerta_envio_unico.sql
COPY sql/intranet/08_alerta_campos.sql /app/sql/intranet/08_alerta_campos.sql
COPY sql/intranet/12_alerta_labores_diario.sql /app/sql/intranet/12_alerta_labores_diario.sql

ENV TZ=America/Santiago
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/chatai/backend:/app
CMD ["python", "-m", "alerta_labores_diario", "run"]
