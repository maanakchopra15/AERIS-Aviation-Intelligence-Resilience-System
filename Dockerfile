# Build the React UI using the existing Vite configuration.
FROM node:22-bookworm-slim AS frontend
WORKDIR /app/Frontend
COPY Frontend/package*.json ./
RUN npm ci
COPY Frontend/ ./
RUN npm run build

FROM python:3.12-slim AS application
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY Backend/requirements.txt /app/Backend/requirements.txt
RUN pip install --no-cache-dir -r Backend/requirements.txt
COPY Backend/ /app/Backend/
COPY Data/aeris.db /app/Data/aeris.db
COPY Testing/recovery_local_search_results.json /app/Testing/recovery_local_search_results.json
COPY --from=frontend /app/Frontend/dist /app/Frontend/dist
EXPOSE 10000
CMD ["sh", "-c", "uvicorn main:app --app-dir Backend --host 0.0.0.0 --port ${PORT:-10000}"]
