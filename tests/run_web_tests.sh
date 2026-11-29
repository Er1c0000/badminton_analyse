#!/usr/bin/env bash
# 运行全部工作台验收测试：bash tests/run_web_tests.sh [端口]
#
# 测试会在 doubles02 上写入选区和标注。这里在测试前把用户的真实文件备份，
# 每个测试开始前给一个干净的初始状态，全部测完（包括出错中断）都原样还原。
# 绝不能用 git checkout 或直接删除来“清理”——那会丢掉用户在工作台里做的修改。
set -u
cd "$(dirname "$0")/.."
PORT=${1:-8766}
FILES=(labels/doubles02_segments.json configs/doubles02_roi.json labels/doubles01_segments.json)
BACKUP=$(mktemp -d)
for f in "${FILES[@]}"; do
  if [ -f "$f" ]; then mkdir -p "$BACKUP/$(dirname "$f")" && cp -p "$f" "$BACKUP/$f"; fi
done
H01=$(sha256sum labels/doubles01_segments.json 2>/dev/null | cut -c1-16)

restore() {
  for f in "${FILES[@]}"; do
    if [ -f "$BACKUP/$f" ]; then cp -p "$BACKUP/$f" "$f"; else rm -f "$f"; fi
  done
}
cleanup() {
  restore
  pid=$(netstat -ano | grep "127.0.0.1:$PORT " | grep LISTENING | awk '{print $5}' | head -1)
  [ -n "$pid" ] && taskkill //PID "$pid" //F > /dev/null
  echo "已还原用户文件：${FILES[*]}"
  [ "$H01" = "$(sha256sum labels/doubles01_segments.json 2>/dev/null | cut -c1-16)" ] && echo "doubles01 标注未改动" || echo "!! doubles01 标注被改动（已从备份还原）"
}
trap cleanup EXIT

export PYTHONPATH=src
validation/Badminton-Tracker/.venv/Scripts/python.exe -m badminton_review web --no-browser --port "$PORT" > working/test/web.log 2>&1 &
for i in $(seq 1 30); do curl -s -o /dev/null "localhost:$PORT/" && break; sleep 0.5; done

for t in web_w1 web_roi_review web_split_merge; do
  restore
  rm -f labels/doubles02_segments.json      # 每个测试从“doubles02 没有人工标注”的状态开始
  printf "%-18s" "$t"
  timeout 180 node "tests/$t.mjs" "$PORT" working/test | tail -1
done
