#!/usr/bin/env bash
#
# autoNews 每日运行包装脚本（供本地 cron 调用）。
# cron 的环境非常精简（PATH 短、不加载 shell profile、工作目录是 $HOME），
# 因此这里显式设置 PATH、cd 到项目根，并加上加锁、超时与按天日志。
#
# 手动测试： scripts/run_daily.sh run --dry-run
# 正常每日： scripts/run_daily.sh            （等价于 run --since 24h --limit 30）

set -uo pipefail
umask 077

# 1) 先把 PATH 设好（必须在调用任何外部命令之前；cron 下 PATH 可能近乎为空）
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin"

# 2) 定位项目根（脚本所在目录的上一级）并切换过去
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR" || { echo "cannot cd to $PROJECT_DIR" >&2; exit 1; }

# 3) 日志：.runtime/logs/run-YYYY-MM-DD.log
LOG_DIR="$PROJECT_DIR/.runtime/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/run-$(date +%Y-%m-%d).log"

# 4) 运行参数：默认抓取近 24h、最多 30 条；命令行可覆盖（便于手动 dry-run 测试）
if [ "$#" -gt 0 ]; then
  ARGS=("$@")
  RUN_CLEANUP=0
else
  ARGS=(run --since 24h --limit 30)
  RUN_CLEANUP=1
fi

# 5) flock 防止与上一次尚未结束的运行重叠
exec 9>"$PROJECT_DIR/.runtime/cron.lock"
if ! flock -n 9; then
  echo "[$(date -Is)] previous run still active, skipping" >>"$LOG_FILE"
  exit 0
fi

# 6) 执行（日报默认 12 小时，可用 AUTONEWS_TIMEOUT 覆盖；清理阶段默认 10 分钟，
# 可用 AUTONEWS_CLEANUP_TIMEOUT 覆盖）；整段输出进日志
AUTONEWS_BIN="$PROJECT_DIR/.venv/bin/autonews"
if [ ! -x "$AUTONEWS_BIN" ]; then
  echo "[$(date -Is)] missing $AUTONEWS_BIN; run 'uv sync --frozen' first" >>"$LOG_FILE"
  exit 1
fi
{
  echo "[$(date -Is)] starting: $AUTONEWS_BIN ${ARGS[*]}  (cwd=$PROJECT_DIR)"
  timeout --signal=TERM --kill-after=60s \
    "${AUTONEWS_TIMEOUT:-43200}" "$AUTONEWS_BIN" "${ARGS[@]}"
  run_code=$?
  echo "[$(date -Is)] command finished exit=$run_code"

  cleanup_code=0
  if [ "$RUN_CLEANUP" -eq 1 ]; then
    # Cleanup is an independent daily stage. It must still run when the news
    # command returns non-zero after a partial success (for example, a local
    # save followed by a failed external sync).
    echo "[$(date -Is)] starting: $AUTONEWS_BIN cleanup --retention-days 30"
    timeout --signal=TERM --kill-after=60s \
      "${AUTONEWS_CLEANUP_TIMEOUT:-600}" \
      "$AUTONEWS_BIN" cleanup --retention-days 30
    cleanup_code=$?
    echo "[$(date -Is)] cleanup finished exit=$cleanup_code"
  fi

  final_code=$run_code
  if [ "$final_code" -eq 0 ]; then
    final_code=$cleanup_code
  fi
  echo "[$(date -Is)] finished exit=$final_code"
  exit "$final_code"
} >>"$LOG_FILE" 2>&1
