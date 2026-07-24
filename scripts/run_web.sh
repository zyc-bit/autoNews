#!/usr/bin/env bash
#
# autoNews 内网 web 服务（FastAPI:8000 + 前端静态产物托管）启动脚本。
# cron/@reboot 的环境非常精简（PATH 短、不加载 shell profile、工作目录是
# $HOME），因此这里显式设置 PATH、cd 到项目根，并加上加锁与按天日志。
#
# crontab 安装（机器重启后自动拉起；执行一次 `crontab -e` 粘贴下面这行）：
#   @reboot /home/autonews/autonews/scripts/run_web.sh
#
# 手动操作：
#   scripts/run_web.sh                          # 启动（已在运行则跳过）
#   kill "$(cat .runtime/web.pid)"              # 停止
#
# 日志：.runtime/logs/web-YYYYMMDD.log

set -uo pipefail
umask 077

# 1) 先把 PATH 设好（必须在调用任何外部命令之前；cron 下 PATH 可能近乎为空）
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin"

# 2) 定位项目根（脚本所在目录的上一级）并切换过去
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR" || { echo "cannot cd to $PROJECT_DIR" >&2; exit 1; }

# 3) 日志与 pid 文件
LOG_DIR="$PROJECT_DIR/.runtime/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/web-$(date +%Y%m%d).log"
PID_FILE="$PROJECT_DIR/.runtime/web.pid"

# 4) flock 防止并发的两次启动互相踩（子进程关闭 fd 9，锁只管启动临界区）
exec 9>"$PROJECT_DIR/.runtime/web.lock"
if ! flock -n 9; then
  echo "[$(date -Is)] another run_web.sh instance is active, skipping" >>"$LOG_FILE"
  exit 0
fi

# 5) 进程存活检查：已在运行则直接退出
if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "[$(date -Is)] web server already running (pid $(cat "$PID_FILE")), skipping" >>"$LOG_FILE"
  exit 0
fi

# 6) nohup 后台启动 uvicorn；2 秒后确认进程存活
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
  echo "[$(date -Is)] missing $PYTHON_BIN; run 'uv sync --frozen' first" >>"$LOG_FILE"
  exit 1
fi
{
  echo "[$(date -Is)] starting: uvicorn autonews.webapi:app --host 0.0.0.0 --port 8000 (cwd=$PROJECT_DIR)"
  nohup "$PYTHON_BIN" -m uvicorn autonews.webapi:app --host 0.0.0.0 --port 8000 9>&- >>"$LOG_FILE" 2>&1 &
  pid=$!
  echo "$pid" >"$PID_FILE"
  sleep 2
  if kill -0 "$pid" 2>/dev/null; then
    echo "[$(date -Is)] web server started (pid $pid)"
  else
    echo "[$(date -Is)] web server failed to start; see log above"
    exit 1
  fi
} >>"$LOG_FILE" 2>&1
