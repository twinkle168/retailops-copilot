FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /app/data /app/seed \
    && if [ -f /app/data/retail.db ]; then cp /app/data/retail.db /app/seed/retail.db; fi

EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=8s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:8001/api/health', timeout=5).status == 200"

# 命名卷为空时优先复制镜像内种子库；没有种子库时从挂载的原始 Excel 构建。
# SQLite 因此运行在 Docker VM 的原生文件系统，而不是跨 Windows 绑定挂载。
CMD ["sh", "-c", "if [ ! -f data/retail.db ]; then if [ -f /app/seed/retail.db ]; then cp /app/seed/retail.db data/retail.db; else python scripts/build_db.py --source \"${RETAILOPS_SOURCE:-/app/seed_raw/Online Retail.xlsx}\"; fi; fi && exec uvicorn retailops.api:app --host 0.0.0.0 --port 8001"]

