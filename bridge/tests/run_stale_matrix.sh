#!/usr/bin/env bash
# CT-STALE 真机测试矩阵驱动（IBus 会话内运行）
#
# 前置：
#   1. 已登录真实 IBus 会话（X11 或 Wayland+XWayland 均可，客户端强制 GDK_BACKEND=x11）
#   2. auritype 引擎已注册且激活（未注册则先跑 ./install-dev.sh）
#   3. 依赖：xdotool、python3-gi、gtk3（无需 wmctrl）
#
# 用法：  ./run_stale_matrix.sh
# 产出：
#   tests/stale_matrix.log        —— 客户端 stdout + 场景动作
#   tests/stale_matrix_result.txt —— PASS/FAIL/NOTE 汇总
# 断言数据源：引擎日志 ~/.local/state/auritype-<uid>.log（CT-STALE 钩子输出）
#   结果填入 EVD-IBUS-STALE-<NN>.yaml（证据模板 verifier/results/.../EVD-IBUS-STALE-TEMPLATE.yaml）
set -u
cd "$(dirname "$0")"
LOG=stale_matrix.log
RESULT=stale_matrix_result.txt
: > "$LOG"
: > "$RESULT"

# 引擎日志定位（wrapper.py 的 setup_logger 同规则）
ENG_LOG="${XDG_STATE_HOME:-$HOME/.local/state}/auritype-$(id -u).log"
[ -f "$ENG_LOG" ] || ENG_LOG="/tmp/auritype-$(id -u).log"
eng_snapshot() { wc -l < "$ENG_LOG" 2>/dev/null || echo 0; }
# wait_log <pattern> <start_line> [timeout_s]：轮询引擎日志新增行
wait_log() {
  local pat="$1" start="$2" t="${3:-6}" i=0
  while [ "$i" -lt "$t" ]; do
    if tail -n +"$((start+1))" "$ENG_LOG" 2>/dev/null | grep -q "$pat"; then return 0; fi
    sleep 1; i=$((i+1))
  done
  return 1
}

pass=0; fail=0
note() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }
check() { # check <name> <cond>
  if [ "$2" = "1" ]; then echo "PASS  $1" | tee -a "$RESULT" "$LOG"; pass=$((pass+1));
  else echo "FAIL  $1" | tee -a "$RESULT" "$LOG"; fail=$((fail+1)); fi
}
record_note() { echo "NOTE  $1" | tee -a "$RESULT" "$LOG"; }

note "== CT-STALE matrix start =="

# 0) 前置校验：引擎已注册 + 激活 + 工具存在
if ! command -v xdotool >/dev/null; then
  note "缺少 xdotool：sudo apt install xdotool"; exit 2
fi
if ! ibus list-engine 2>/dev/null | grep -q auritype; then
  note "引擎未注册：请先 ./install-dev.sh"; exit 2
fi
ibus engine auritype 2>/dev/null || true
note "active engine: $(ibus engine)"
[ -f "$ENG_LOG" ] || note "警告：引擎日志不存在（$ENG_LOG），引擎可能从未被拉起"

# 1) 启动双窗口客户端（X11 后端，保证 xdotool 可驱动焦点）
GDK_BACKEND=x11 python3 stale_test_client.py >> "$LOG" 2>&1 &
CLIENT=$!
sleep 2
WIN_A=$(xdotool search --sync --name "Stale Test - Window A" 2>/dev/null | tail -1)
WIN_B=$(xdotool search --sync --name "Stale Test - Window B" 2>/dev/null | tail -1)
note "windows: A=$WIN_A B=$WIN_B"
focus_is() { [ "$(xdotool getwindowfocus 2>/dev/null)" = "$1" ]; }

# 2) S1 焦点切换 / 输入上下文隔离：客户端启动时 B 先聚焦（已有会话）；
#    激活 A => A 上下文首次聚焦 => 应新增独立会话（新 Session_UID）
S0_SESSIONS=$(grep -c "AuritypeRuntime session created" "$ENG_LOG" 2>/dev/null || echo 0)
xdotool windowactivate --sync "$WIN_A" 2>/dev/null; sleep 1
S1_AFTER_A=$(grep -c "AuritypeRuntime session created" "$ENG_LOG" 2>/dev/null || echo 0)
if [ "$S1_AFTER_A" -gt "$S0_SESSIONS" ]; then check "S1 激活 A 产生独立 session（上下文隔离）" 1; else check "S1 激活 A 产生独立 session（上下文隔离）" 0; fi
if focus_is "$WIN_A"; then check "S1 focus actually moved to A" 1; else check "S1 focus actually moved to A" 0; fi
xdotool type --delay 50 "nihao"; sleep 1
note "typed 'nihao' in A"
xdotool windowactivate --sync "$WIN_B" 2>/dev/null; sleep 1
note "activated B"
if focus_is "$WIN_B"; then check "S1 focus moved to B (preedit 切换场景)" 1; else check "S1 focus moved to B (preedit 切换场景)" 0; fi
if grep -q '^\[B\] BUFFER=' "$LOG"; then check "S1 B 缓冲未被 A 污染" 0; else check "S1 B 缓冲未被 A 污染" 1; fi

# 3) S2 组合切换 + 陈旧 ACK：F5 快照 -> 继续输入（组合代次+）-> F6 应 -9 -> F7 应 0
S2_BASE=$(eng_snapshot)
ibus engine auritype 2>/dev/null || true   # 防 daemon 回退到 xkb:us
xdotool windowactivate --sync "$WIN_A" 2>/dev/null; sleep 1
xdotool type --delay 50 "nihao"; sleep 1
if wait_log "CT-STALE key keyval=0x6e" "$S2_BASE"; then check "S2 按键已路由到引擎（'n'=0x6e）" 1; else check "S2 按键已路由到引擎（'n'=0x6e）" 0; fi
xdotool key F5; sleep 1            # 快照当前 epoch（此刻组合代次）
xdotool type --delay 50 "shi"; sleep 1   # 继续输入 => 组合代次递增 => F5 快照变陈旧
xdotool key F6; sleep 1            # 用快照发 ACK => 期望 -9
if wait_log "CT-STALE F6 stale-ack -> -9" "$S2_BASE"; then check "S2 陈旧 ACK 被拒 (IME_ERR_STALE=-9)" 1; else check "S2 陈旧 ACK 被拒 (IME_ERR_STALE=-9)" 0; fi
xdotool key F7; sleep 1            # 用当前 epoch 发 ACK => 期望 0
if wait_log "CT-STALE F7 current-ack -> 0" "$S2_BASE"; then check "S2 当前 ACK 接受 (=0)" 1; else check "S2 当前 ACK 接受 (=0)" 0; fi

# 4) S3 引擎重启（诊断）：pkill 后必须让全新输入上下文聚焦，IBus 才会重拉引擎；
#    复用旧窗口不会触发（上下文仍挂着已死引擎）。dummy backend 的 g_restart_gen
#    是进程内静态量，跨进程重启归零 => 新进程首个 sid 会复用 1<<32（已知局限，001b 归 Rust core）。
S3_BASE=$(eng_snapshot)
OLD_PID=$(pgrep -f 'src/main.py' | head -1)
OLD_SIDS=$(grep "session created: sid=" "$ENG_LOG" 2>/dev/null | sed -n 's/.*sid=\([0-9]*\).*/\1/p' | tr '\n' ' ')
note "S3: killing engine pid=$OLD_PID (all sids so far: $OLD_SIDS)"
pkill -f 'src/main.py'; sleep 2
# 全新探针客户端（新输入上下文）强制 IBus 重新拉起引擎进程
GDK_BACKEND=x11 python3 stale_test_client.py >> "$LOG" 2>&1 &
PROBE=$!
sleep 3
NEW_PID=$(pgrep -f 'src/main.py' | head -1)
NEW_SIDS=$(tail -n +"$((S3_BASE+1))" "$ENG_LOG" 2>/dev/null | grep "session created: sid=" | sed -n 's/.*sid=\([0-9]*\).*/\1/p' | tr '\n' ' ')
kill "$PROBE" 2>/dev/null
note "S3: new engine pid=$NEW_PID new sids after restart: $NEW_SIDS"
if [ -n "$NEW_PID" ] && [ "$NEW_PID" != "$OLD_PID" ]; then check "S3 引擎进程已重启" 1; else check "S3 引擎进程已重启" 0; fi
record_note "S3 观察：新进程首个 sid 若复用 1<<32（4294967296），说明 dummy 未持久化重启命名空间，跨进程重启隔离由 Rust core(001b) 负责（预期，非缺陷）"

# 5) S4 ABA：同序列不同前缀区分 —— 由运行时前缀校验覆盖（prototype T11/冒烟已证），真机仅记录覆盖
record_note "S4 ABA 由 runtime 前缀校验覆盖（C prototype T11 已证 44/44），此处为场景覆盖记录"

# 6) 清理
kill "$CLIENT" 2>/dev/null
pkill -f "stale_test_client.py" 2>/dev/null

note "== CT-STALE matrix end: PASS=$pass FAIL=$fail =="
echo "summary: PASS=$pass FAIL=$fail" >> "$RESULT"
echo "--- engine log tail (CT-STALE) ---" >> "$RESULT"
grep "CT-STALE" "$ENG_LOG" 2>/dev/null | tail -20 >> "$RESULT" || true
exit $((fail>0))
echo "log: $LOG ; result: $RESULT"
exit $((fail>0))
