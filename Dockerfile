FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY saboot ./saboot
COPY web ./web
COPY knowledge ./knowledge
CMD exec uvicorn saboot.server:app --host 0.0.0.0 --port ${PORT:-8080} --ws-ping-interval 20
