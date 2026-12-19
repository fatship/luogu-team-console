#!/usr/bin/env bash
# 一键升级：备份 -> 校验配置 -> 拉取指定版本 -> 安装依赖 -> 破缓存 -> 重启 -> 健康检查
# 用法：
#   ./deploy.sh              # 升级到 origin/main
#   ./deploy.sh v1.2.0       # 升级到指定 tag（也支持分支名）

set -euo pipefail

PROJECT_DIR="/opt/luogu-team-console"
SERVICE_NAME="luogu-console"
PORT="${PORT:-8123}"
TARGET="${1:-origin/main}"

cd "$PROJECT_DIR"
echo "==> 升级目标：$TARGET"

if [ ! -f .env ]; then
  echo "错误：缺少 $PROJECT_DIR/.env，请先从 .env.example 复制并填写。"
  exit 1
fi

# 校验 .env 是否包含 .env.example 中声明的所有键
missing=0
while IFS= read -r key; do
  [ -z "$key" ] && continue
  if ! grep -q "^${key}=" .env; then
    echo "缺少配置项：$key"
    missing=1
  fi
done < <(grep -v '^#' .env.example | cut -d= -f1 | grep -v '^$')
if [ "$missing" -ne 0 ]; then
  echo "配置不完整，请先补全 .env 再升级。"
  exit 1
fi

mkdir -p backups
STAMP="$(date +%F-%H%M)"
BACKUP="backups/coach-preupgrade-${STAMP}.db"
if [ -f coach.db ]; then
  cp coach.db "$BACKUP"
  echo "==> 已备份数据库：$BACKUP"
else
  echo "==> 未发现 coach.db，按全新库处理"
fi
cp .env "backups/env-preupgrade-${STAMP}"

# 还原上次部署脚本改动过的静态资源版本号，避免工作区有未提交改动
git checkout -- app/static/ 2>/dev/null || true

git fetch --all --tags
git checkout "$TARGET"
echo "==> 当前提交：$(git rev-parse --short HEAD)"

if [ -f .venv/bin/activate ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
else
  echo "错误：未找到 .venv，请先执行 python3 -m venv .venv && pip install -r requirements.txt"
  exit 1
fi
pip install -r requirements.txt

# 自动提升静态资源版本号，避免浏览器继续使用旧 CSS/JS 缓存
sed -i -E "s/\?v=[0-9]+/?v=$(date +%s)/g" app/static/*.html
echo "==> 已刷新静态资源版本号"

sudo systemctl restart "$SERVICE_NAME"
sleep 2

if curl -fsS "http://127.0.0.1:${PORT}/login" >/dev/null; then
  echo "==> 升级完成：$TARGET"
  echo "    日志：sudo journalctl -u $SERVICE_NAME -f"
else
  echo "!! 升级后健康检查失败，请查看："
  echo "   sudo journalctl -u $SERVICE_NAME -n 50 --no-pager"
  echo "回滚步骤："
  echo "   cd $PROJECT_DIR"
  echo "   git checkout <上一个 tag 或提交>"
  if [ -f "$BACKUP" ]; then
    echo "   cp $BACKUP coach.db"
  fi
  echo "   sudo systemctl restart $SERVICE_NAME"
  exit 1
fi
