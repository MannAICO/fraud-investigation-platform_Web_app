# Stage 1: build the React frontend
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build -- --outDir /web/dist

# Stage 2: Python backend that serves the API and the built frontend
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY data/ data/
COPY evals/ evals/
COPY --from=web /web/dist backend/app/static
RUN useradd --create-home appuser && mkdir -p models && chown -R appuser /app
USER appuser
WORKDIR /app/backend
EXPOSE 8000
# On start: set up the database (migrations, data, model, policies; skipped if already done), then serve
CMD ["sh", "-c", "python -m scripts.bootstrap && uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
