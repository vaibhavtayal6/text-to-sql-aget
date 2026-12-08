# FastAPI backend: the agent, the SQL sandbox, auth and chat history.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    T2S_DATA_DIR=/data T2S_DB_PATH=/data/warehouse.db
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py evals.json ./

# Run as a non-root user; /data holds history.db, the demo and uploaded datasets.
RUN useradd --create-home app && mkdir -p /data && chown app /data
USER app
VOLUME /data
EXPOSE 8000

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
