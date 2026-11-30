#!/usr/bin/env bash
# 运行全部工作台验收测试：bash tests/run_web_tests.sh [端口]
#
# 测试会在 doubles02 上写入选区和标注。这里在测试前把用户的真实文件备份，
# 每个测试开始前给一个干净的初始状态，全部测完（包括出错中断）都原样还原。
# 绝不能用 git checkout 或直接删除来“清理”——那会丢掉用户在工作台里做的修改。
set -u
cd "$(dirname "$0")/.."
PORT=${1:-8766}
FILES=(labels/doubles02_segments.json configs/doubles02_roi.json configs/doubles02_court.json labels/doubles01_segments.json outputs/doubles02/camera.json labels/doubles03_games.json)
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

if [ -z "${ONLY:-}" ]; then   # 先跑后端分析的 Python 检查（只读）
  echo "== test_analysis"
  PYTHONIOENCODING=utf-8 validation/Badminton-Tracker/.venv/Scripts/python.exe tests/test_analysis.py | grep -E "^FAIL|全部通过|失败" | sed 's/^/   /'
fi
for t in ${ONLY:-web_w1 web_roi_review web_split_merge web_camera_roi web_calibrate web_layers web_topview web_games}; do
  restore
  rm -f labels/doubles02_segments.json configs/doubles02_court.json   # 每个测试从“doubles02 没有人工标注、没有场地标定”的状态开始
  if [ "$t" = web_camera_roi ]; then        # 给 doubles02 造一个“摄像机被碰过”的两段机位
    printf '{"video_id":"doubles02","segments":[{"from_s":0.0,"to_s":60.0,"shift_px":[0,0]},{"from_s":70.0,"to_s":126.27,"shift_px":[12,3]}],"unstable":[[60.0,70.0]]}' > outputs/doubles02/camera.json
  else
    rm -f outputs/doubles02/camera.json
  fi
  echo "== $t"
  timeout 180 node "tests/$t.mjs" "$PORT" working/test | grep -E "^(FAIL|ERROR)|通过$" | sed 's/^/   /'
done
