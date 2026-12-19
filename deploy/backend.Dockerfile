FROM python:3.12-slim
WORKDIR /opt/doghunt/backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
RUN pip install --no-cache-dir uv==0.12.8
COPY backend/pyproject.toml backend/uv.lock ./
# Install the official CPU wheel in place of the GPU distribution on Linux.
RUN uv export --locked --extra embed --extra research --no-dev --no-hashes --no-header --no-emit-project \
      --no-emit-package torch --no-emit-package triton > /tmp/locked.txt \
    && sed -E '/^(cuda-|nvidia-|triton(==|>=))/d' /tmp/locked.txt > /tmp/cpu.txt \
    && uv venv /opt/venv \
    && uv pip install --python /opt/venv/bin/python --index-url https://download.pytorch.org/whl/cpu 'torch==2.15.0' \
    && uv pip install --python /opt/venv/bin/python --no-deps -r /tmp/cpu.txt
COPY scripts/fetch_nba_odds.py ../scripts/
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/app ./app
COPY docs/knowledge ../docs/knowledge
CMD ["sh", "-ec", "alembic upgrade head && exec uvicorn app.main:app --uds /run/doghunt/backend.sock --forwarded-allow-ips='*'"]
