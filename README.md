# AERIS — Aviation Intelligence & Resilience System

Research-only airport disruption simulation built with React + FastAPI, SQLite and OR-Tools.

## Deploy on Render

1. Upload the contents of this folder to the **root** of your existing GitHub repository.
2. In Render, select **New > Blueprint**, connect this repository and select `main`.
3. Review the included `render.yaml`, select the free plan (if available) and deploy.
4. After deployment, open `/api/health` and then `/`.

The Docker image compiles React and serves it from FastAPI on the same origin, so no API URL or CORS changes are required. The included SQLite scenario is read-only. `Testing/` output is ephemeral on Render's free service; retain final benchmark records separately. Free services may spin down and have limited resources; OR-Tools recovery searches may time out under load.

## Local development

Backend: `py -3.13 -m uvicorn main:app --app-dir Backend --reload`
Frontend: `cd Frontend && npm ci && npm run dev`

The full historical datasets from your original project ZIP are intentionally excluded from this deployment package. Keep the original ZIP offline as the development archive.
