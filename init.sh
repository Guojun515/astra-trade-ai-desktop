#!/usr/bin/env bash
# AstraTrade AI 环境初始化脚本（Linux / macOS / WSL）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

WITH_UI=1
WITH_AI=1
WITH_CHAT=1
WITH_FACTORS=1
WITH_DEV=1
MODE_SET=0

# 避免继承全局 pip target，把依赖装到项目根目录。
unset PIP_TARGET

usage() {
    cat <<'EOF'
用法: ./init.sh [选项]

选项:
  --minimal   只安装核心依赖，不安装 UI / AI / chat / factors 可选依赖
  --ui        仅安装桌面 UI 依赖（PySide6、pyqtgraph）
  --ai        安装 AI 相关依赖（ai + chat/report + factors）
  --all       安装 UI + AI + chat + factors（默认）
  --no-dev    不安装 pytest/ruff/mypy/pyinstaller
  --help      显示帮助

默认行为: 安装核心 + UI + AI/chat/factors + 开发工具，并执行数据库迁移。
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --minimal)
            MODE_SET=1
            WITH_UI=0
            WITH_AI=0
            WITH_CHAT=0
            WITH_FACTORS=0
            ;;
        --ui)
            if [[ "$MODE_SET" == "0" ]]; then
                WITH_UI=0
                WITH_AI=0
                WITH_CHAT=0
                WITH_FACTORS=0
            fi
            MODE_SET=1
            WITH_UI=1
            ;;
        --ai)
            if [[ "$MODE_SET" == "0" ]]; then
                WITH_UI=0
                WITH_AI=0
                WITH_CHAT=0
                WITH_FACTORS=0
            fi
            MODE_SET=1
            WITH_AI=1
            WITH_CHAT=1
            WITH_FACTORS=1
            ;;
        --all)
            MODE_SET=1
            WITH_UI=1
            WITH_AI=1
            WITH_CHAT=1
            WITH_FACTORS=1
            ;;
        --no-dev)
            WITH_DEV=0
            ;;
        --help | -h)
            usage
            exit 0
            ;;
        *)
            echo "未知参数: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

# 兼容 uv 的常见安装位置。
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

echo "============================================================"
echo " AstraTrade AI - 环境初始化"
echo " 项目目录: $ROOT"
echo " 可选依赖: UI=$WITH_UI  AI=$WITH_AI  CHAT=$WITH_CHAT  FACTORS=$WITH_FACTORS  开发工具=$WITH_DEV"
echo "============================================================"
echo

find_python() {
    local candidate
    for candidate in python3.11 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 \
            && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)' >/dev/null 2>&1; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

if command -v uv >/dev/null 2>&1; then
    echo "[1/4] 使用 uv 同步依赖..."
    uv_args=(sync --python 3.11)
    if [[ "$WITH_UI" == "1" ]]; then
        uv_args+=(--extra ui)
    fi
    if [[ "$WITH_AI" == "1" ]]; then
        uv_args+=(--extra ai)
    fi
    if [[ "$WITH_CHAT" == "1" ]]; then
        uv_args+=(--extra chat)
    fi
    if [[ "$WITH_FACTORS" == "1" ]]; then
        uv_args+=(--extra factors)
    fi
    if [[ "$WITH_DEV" == "0" ]]; then
        uv_args+=(--no-dev)
    fi
    uv "${uv_args[@]}"

    VPY="$ROOT/.venv/bin/python"
    if [[ ! -x "$VPY" ]]; then
        echo "未找到虚拟环境 Python: $VPY" >&2
        exit 1
    fi
else
    echo "[1/4] 未找到 uv，使用 venv + pip 初始化..."
    if ! PY_CMD="$(find_python)"; then
        echo
        echo "未找到 Python 3.11。" >&2
        echo "请安装 Python 3.11.x 或先安装 uv: https://docs.astral.sh/uv/" >&2
        echo "注意: 本项目要求 Python ^3.11，不支持 3.12。" >&2
        exit 1
    fi

    if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
        echo "创建虚拟环境 .venv..."
        "$PY_CMD" -m venv .venv
    fi
    VPY="$ROOT/.venv/bin/python"

    # uv 创建的 venv 可能没有 pip，回退模式需要先补齐。
    if ! "$VPY" -m pip --version >/dev/null 2>&1; then
        echo "安装 pip 到 .venv..."
        "$VPY" -m ensurepip --upgrade
    fi

    echo "[2/4] 升级 pip/setuptools/wheel..."
    "$VPY" -m pip install --upgrade pip setuptools wheel

    extras=""
    if [[ "$WITH_UI" == "1" ]]; then
        extras="ui"
    fi
    if [[ "$WITH_AI" == "1" ]]; then
        extras="${extras:+$extras,}ai"
    fi
    if [[ "$WITH_CHAT" == "1" ]]; then
        extras="${extras:+$extras,}chat"
    fi
    if [[ "$WITH_FACTORS" == "1" ]]; then
        extras="${extras:+$extras,}factors"
    fi
    target="."
    if [[ -n "$extras" ]]; then
        target=".[$extras]"
    fi

    echo "[3/4] 安装项目依赖: $target"
    "$VPY" -m pip install -e "$target"

    if [[ "$WITH_DEV" == "1" ]]; then
        echo "安装开发工具..."
        "$VPY" -m pip install pytest pytest-asyncio ruff mypy pyinstaller
    fi
fi

if [[ ! -f ".env" ]]; then
    if [[ -f ".env.example" ]]; then
        cp .env.example .env
        echo "[4/4] 已创建 .env（请按需调整运行参数）"
    else
        echo "警告: 未找到 .env.example，跳过 .env 创建" >&2
    fi
else
    echo "[4/4] .env 已存在，保留现有配置"
fi

mkdir -p data logs

echo "执行数据库迁移..."
"$VPY" -c "from astra_trade.backend.infra.db.migrate import upgrade; upgrade()"

echo "验证安装..."
"$VPY" -m astra_trade --version

echo
echo "============================================================"
echo " 初始化完成"
echo "============================================================"
echo
echo "启动方式（在项目根目录执行）:"
echo "  一键启动后台 + UI:"
echo "    .venv/bin/python -m astra_trade"
echo "  只启动后台服务:"
echo "    .venv/bin/python -m astra_trade.backend.main"
echo "  运行测试:"
echo "    .venv/bin/python -m pytest -q"
echo
echo "实盘/模拟盘前请先检查 .env，并保持交易所账户的交易开关为关闭状态"
echo "直到完成模拟盘验收。"
echo "============================================================"
