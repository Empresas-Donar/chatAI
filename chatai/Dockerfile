FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libcairo2-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY chatai/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy app source, shared modules, and BigQuery client used by chat
COPY chatai/ ./chatai/
COPY core/ ./core/
COPY sql/intranet/09_alerta_reporte_contratistas.sql /app/sql/intranet/09_alerta_reporte_contratistas.sql
# Alerta tarjas + daily approval (#206). Idempotent; the 08:00 job runs the same files.
COPY sql/intranet/05_alerta_tarjas.sql sql/intranet/06_alerta_mensaje.sql sql/intranet/07_alerta_envio_unico.sql sql/intranet/08_alerta_campos.sql sql/intranet/10_tarjas_aprobacion_diaria.sql /app/sql/intranet/
COPY mcp_server/bigquery_client.py ./mcp_server/bigquery_client.py

RUN mkdir -p /app/uploads

EXPOSE 8080

CMD ["python", "-m", "uvicorn", "chatai.backend.main:app", "--host", "0.0.0.0", "--port", "8080"]
