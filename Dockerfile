FROM node:22-slim AS frontend
WORKDIR /app/frontend
RUN corepack enable
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY data/ data/
COPY --from=frontend /app/frontend/dist frontend/dist
RUN useradd --create-home agartha && mkdir -p .agartha && chown agartha .agartha
USER agartha
ENV PYTHONPATH=/app/backend GIT_PYTHON_REFRESH=quiet
EXPOSE 8000
CMD ["uvicorn", "agartha.main:app", "--host", "0.0.0.0", "--port", "8000"]
