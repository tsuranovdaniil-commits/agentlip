FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ /app/ingest/

# Манифест, реестр подключений и ключ шифрования — на отдельном томе.
VOLUME ["/data"]

EXPOSE 8000

# Служба управления источниками. Разовые команды — через override:
#   docker compose exec local_ingest python -m ingest status
ENTRYPOINT ["python", "-m", "ingest"]
CMD ["serve"]
