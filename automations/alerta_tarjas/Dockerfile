FROM python:3.12-slim-bookworm

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alerta_tarjas ./alerta_tarjas

ENV TZ=America/Santiago
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "alerta_tarjas", "run"]
