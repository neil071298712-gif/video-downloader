# 多平台影音下載 — 一鍵部署用 Dockerfile
# 基礎映像已含 Python；這裡再裝 FFmpeg（合併 / 轉檔必需），其餘用 pip 安裝。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# FFmpeg + curl（健康檢查用）
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先裝依賴（利用 Docker 層快取）
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# 後端程式碼與前端靜態檔
COPY backend/ ./backend/

WORKDIR /app/backend

# Render / Railway / Fly 會注入 $PORT；本機預設 8000
ENV HOST=0.0.0.0 \
    PORT=8000 \
    MAX_CONCURRENT_JOBS=2 \
    MAX_FILE_MB=800 \
    JOB_TIMEOUT_SECONDS=600 \
    FILE_TTL_SECONDS=3600

EXPOSE 8000

# 用 sh 展開 $PORT；uvicorn 需在 backend/ 目錄下才能找到 app.main
CMD ["sh", "-c", "uvicorn app.main:app --host ${HOST:-0.0.0.0} --port ${PORT:-8000}"]
