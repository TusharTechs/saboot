# The back-office agents (ADK Network Ops + Dispatch) served over A2A.
# Build context is this folder: gcloud run deploy saboot-ops --source ops (see scripts/deploy.sh).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 GOOGLE_GENAI_USE_VERTEXAI=true
WORKDIR /app
COPY requirements.txt ./ops/requirements.txt
RUN pip install --no-cache-dir -r ops/requirements.txt
COPY . ./ops
CMD exec uvicorn ops.server:app --host 0.0.0.0 --port ${PORT:-8080}
