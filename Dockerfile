FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TRACELENS_DB_URL=sqlite:////app/data/tracelens.db \
    TRACELENS_PROVIDER=mock

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY tracelens ./tracelens
COPY scripts ./scripts
COPY examples ./examples

RUN pip install --no-cache-dir . && mkdir -p /app/data

EXPOSE 8000

# 首次启动前执行一次 `docker compose exec tracelens tracelens demo seed` 生成演示数据
CMD ["tracelens", "serve", "--host", "0.0.0.0", "--port", "8000"]