#!/usr/bin/env bash
# 星穹算力台（colab-nexus）Linux / macOS 一键启动脚本

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

BUILD_FRONTEND=0
OVERRIDE_HOST=""
OVERRIDE_PORT=""
OVERRIDE_MODE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --build-frontend)
      BUILD_FRONTEND=1
      shift
      ;;
    --host)
      OVERRIDE_HOST="${2:-}"
      shift 2
      ;;
    --port)
      OVERRIDE_PORT="${2:-}"
      shift 2
      ;;
    --mode)
      OVERRIDE_MODE="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "用法：$0 [--build-frontend] [--host 127.0.0.1] [--port 8765] [--mode simulation|live]"
      exit 0
      ;;
    *)
      echo "[错误] 未知参数：$1" >&2
      exit 1
      ;;
  esac
done

echo "[星穹算力台] 仓库目录：${REPO_ROOT}"

# 加载本地 .env 配置（忽略注释行）
if [[ -f "${REPO_ROOT}/.env" ]]; then
  echo "[星穹算力台] 正在加载本地 .env 配置..."
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

[[ -n "${OVERRIDE_HOST}" ]] && export COLAB_NEXUS_HOST="${OVERRIDE_HOST}"
[[ -n "${OVERRIDE_PORT}" ]] && export COLAB_NEXUS_PORT="${OVERRIDE_PORT}"
[[ -n "${OVERRIDE_MODE}" ]] && export COLAB_NEXUS_MODE="${OVERRIDE_MODE}"

LISTEN_HOST="${COLAB_NEXUS_HOST:-127.0.0.1}"
LISTEN_PORT="${COLAB_NEXUS_PORT:-8765}"

# 自动准备虚拟环境与后端依赖
VENV_PYTHON="${REPO_ROOT}/.venv/bin/python"
if [[ ! -x "${VENV_PYTHON}" ]]; then
  echo "[星穹算力台] 未检测到虚拟环境，正在初始化 .venv..."
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv
    uv pip install --python "${VENV_PYTHON}" -e ".[dev]"
  else
    python3 -m venv .venv
    "${VENV_PYTHON}" -m pip install --upgrade pip
    "${VENV_PYTHON}" -m pip install -e ".[dev]"
  fi
fi

# 按需构建网页前端静态产物
if [[ "${BUILD_FRONTEND}" -eq 1 || ! -f "${REPO_ROOT}/frontend/dist/index.html" ]]; then
  if [[ -f "${REPO_ROOT}/frontend/package.json" ]]; then
    echo "[星穹算力台] 正在安装前端依赖并构建静态面板..."
    (
      cd "${REPO_ROOT}/frontend"
      npm install --no-audit --no-fund
      npm run build
    )
  else
    echo "[星穹算力台] 提示：未发现 frontend/package.json，将以纯后端接口模式启动。"
  fi
fi

echo "[星穹算力台] 服务即将启动：http://${LISTEN_HOST}:${LISTEN_PORT}"
echo "[星穹算力台] 接口文档地址：http://${LISTEN_HOST}:${LISTEN_PORT}/docs"

exec "${VENV_PYTHON}" -m uvicorn app.main:app \
  --app-dir "${REPO_ROOT}/backend" \
  --host "${LISTEN_HOST}" \
  --port "${LISTEN_PORT}"
