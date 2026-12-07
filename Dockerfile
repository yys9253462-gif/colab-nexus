# 星穹算力台（colab-nexus）多阶段生产镜像构建文件
# 说明：第一阶段构建前端静态产物，第二阶段使用精简非特权 Python 运行环境同源托管

# ======================== 第一阶段：构建网页前端 ========================
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend

# 先拷贝依赖清单以充分利用构建缓存
COPY frontend/package*.json ./
RUN if [ -f package-lock.json ]; then \
      npm ci --no-audit --no-fund; \
    else \
      npm install --no-audit --no-fund; \
    fi

# 拷贝前端源码并构建生产静态资产（输出至 /build/frontend/dist）
COPY frontend/ ./
RUN npm run build

# ======================== 第二阶段：精简安全后端运行时 ========================
FROM python:3.12-slim AS runtime

# 禁止生成字节码文件并开启标准输出无缓冲日志
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    COLAB_NEXUS_HOST=0.0.0.0 \
    COLAB_NEXUS_PORT=8765 \
    COLAB_NEXUS_DATA_DIR=/app/data \
    COLAB_NEXUS_FRONTEND_DIST=/app/frontend/dist

WORKDIR /app

# 创建非特权专用运行用户与数据目录
RUN groupadd --gid 10001 nexus \
    && useradd --uid 10001 --gid 10001 --home-dir /app --shell /usr/sbin/nologin nexus \
    && mkdir -p /app/data /app/frontend/dist \
    && chown -R nexus:nexus /app

# 安装后端核心运行依赖
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY backend ./backend
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && chown -R nexus:nexus /app

# 从第一阶段拷入已构建的前端静态产物
COPY --from=frontend-builder --chown=nexus:nexus /build/frontend/dist /app/frontend/dist

# 切换至非特权用户运行，遵循容器最小权限原则
USER nexus

EXPOSE 8765

# 使用内置 Python 标准库执行本地健康检查，无需额外安装 curl
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request, sys; r = urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=4); sys.exit(0 if r.status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8765", "--proxy-headers"]
