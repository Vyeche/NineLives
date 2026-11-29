#!/usr/bin/env bash
# capture.sh — record the YouTube Short's takes live from the hidden test kitty (Xvfb display :97,
# its own socket, stubbed sounds; see scripts/test-kitty.sh). Nothing reaches your real kitty,
# desktop or speakers. Reuses the helpers in scripts/record.sh (fake agents, escape-code states,
# the neutral prompt) and presses the real shortcuts with scripts/xkey.py.
#   bash tools/short/capture.sh WORK_DIR [take1 take2 take3]
# take1: Nine on the sidebar's floor; a tab finishes (Nine hops), one needs you (Nine climbs up to it,
# points and says so), Ctrl+Alt+U goes there. take2 (light): its eyes follow the pointer, it's
# dragged, a click opens its bubble. take3: the settings list's Cat is and Cat size rows.
# For each take, WORK_DIR gets:
#   NAME.mkv        the whole test display, lossless (ffv1), FPS frames a second
#   NAME.meta.json  when the first frame was grabbed, the captions, keys, state changes and close-up
#                   boxes (seconds into the take), the sounds the stubs logged (same clock) and the
#                   sidebar's cell grid
#   NAME.stub.log   the raw stub log (paplay / gdbus calls with their times of day)
#   NAME.text.txt   every window's text at the end of the take, for the privacy check
# Then: python3 tools/short/compose_short.py WORK_DIR OUT.mp4
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../scripts/record.sh
source "$HERE/../../scripts/record.sh"      # REPO T DISP SOCK W CONF; start agent_tab shell_tab state say k tk home
WORK="$(mkdir -p "${1:?usage: capture.sh WORK_DIR [take1 take2 take3]}" && cd "$1" && pwd)"; shift
FPS=30
FONT=12                                      # kitty's own size, 10x20 px cells: the close-ups (2x, 3x)
                                             # are what reads on a phone
SIZE=1080x460                                # the app window in the Short, 1:1 (no scaling): 23 rows,
                                             # four tabs and + New tab (16 rows), and Nine's floor under them
TAKES="${*:-take1 take2 take3}"
# The cat's idle moves are dice rolls: in the test kitty they are seeded, and capture.sh cues the ones
# a take shows (cat_move), so every take is the same (test-kitty.sh, NL_TEST_CAT_DICE)
export NL_TEST_CAT_DICE=9
FAILED=""

ev() { printf '%s\t%s\n' "$(date +%s.%N)" "$*" >> "$WORK/$TAKE.events"; }   # ev KIND ARGS…
beat() { ev beat "$1"$'\x1f'"${2:-}"; }   # beat "Caption|second line" ["Ctrl+Alt+U"]: a new caption from now
focus() { ev focus "$@"; }                   # focus X Y WIDTH HEIGHT [ZOOM]: the close-up's source box from now
                                             # (display px), shown ZOOM times at most (default 2)
key() { ev key "$*"; python3 "$REPO/scripts/xkey.py" "$DISP" "$@"; }        # a real key press
type_text() { ev type "$1"; for ((i = 0; i < ${#1}; i++)); do python3 "$REPO/scripts/xkey.py" "$DISP" --type "${1:i:1}"; sleep 0.28; done; }
type_into() {  # type_into WINDOW_ID TEXT: typed fast, a character at a time (any character; no Enter)
  ev type "$2"; for ((i = 0; i < ${#2}; i++)); do k send-text --match "id:$1" -- "${2:i:1}"; sleep 0.03; done
}
cat_move() { ev cat "$1"; echo "$1" > "$T/state/cat-move"; }   # cat_move wink: the cat plays it within a second
set_state() { ev state "$1" "$2"; state "$1" "$2"; }
first_window() { k ls | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["id"])'; }

setup() {  # setup [dark|light]: a test kitty for the Short, quests off (no badge interrupts the story)
  start "${1:-dark}" "$SIZE" "$FONT"
  touch "$CONF/quests-off"
  # A restart (test-kitty.sh relaunch) starts a new kitty that reads kitty.conf, not start's -o
  # options: give it the same font and window size, so a take with one comes back the same.
  sed -i -e "s/^font_size .*/font_size $FONT/" -e "s/^remember_window_size .*/remember_window_size no/" \
    -e "s/^initial_window_width .*/initial_window_width ${SIZE%x*}/" \
    -e "s/^initial_window_height .*/initial_window_height ${SIZE#*x}/" "$CONF/kitty.conf"
  move_pointer
}
geometry() {  # geometry: the sidebar's cell grid from sidebar.txt → GEOM="LEFT TOP CELL_W CELL_H COLUMNS"
  GEOM=""
  for _ in $(seq 1 30); do
    GEOM="$(sed -n 's/^cells: //p' "$T/state/sidebar.txt" 2>/dev/null)" || true   # (not written yet: try again)
    [ -n "$GEOM" ] && break; sleep 0.2
  done
  [ -n "$GEOM" ] || { echo "${TAKE:-capture.sh}: no cell grid in sidebar.txt" >&2; exit 1; }
  read -r _ _ CW CH COLS <<< "$GEOM"
}
# Close-up boxes (display px, "X Y WIDTH HEIGHT [ZOOM]"), from the cell grid and cat.txt so they
# follow the font size. compose_short.py shows a box as big as fits (2x at most unless it says).
full_box() {  # the whole sidebar, top to floor (about 1.4x): the climb, and the bubble above Nine
  echo "0 0 $((COLS * CW)) ${SIZE#*x}"
}
floor_box() {  # floor_box N: the last two of N tabs, + New tab and Nine's floor, at 2x
  local y=$(((3 * $1 - 4) * CH)); echo "0 $y $((COLS * CW)) $((${SIZE#*x} - y))"
}
cat_box() {  # Nine itself, up close at 3x (where cat.txt says it is drawn)
  local x y px; read -r x y px _ < <(sed -n 's/^cat: //p' "$T/state/cat.txt")
  x=$((x - 30)); y=$((y - 24)); [ "$x" -ge 0 ] || x=0; [ "$y" -ge 0 ] || y=0
  echo "$x $y $((px + 60)) $((px + 24)) 3"
}
settings_box() {  # the settings list over the pane: its rows (64 cells at most), description and keys
  local w="${SIZE%x*}" h="${SIZE#*x}" x=$((COLS * CW))
  echo "$x 0 $((w - CW - x)) $h"
}
catctl() { k kitten "$REPO/tests/cat_ctl.py" "$@" >/dev/null; }   # tests/cat_ctl.py: drive Nine
catval() { sed -n "s/^$1: //p" "$T/state/cat.txt" 2>/dev/null; }
cat_still() {  # wait (up to 8 s) until Nine has stopped walking
  for _ in $(seq 1 80); do
    [[ "$(k kitten "$REPO/tests/cat_ctl.py" state 2>/dev/null)" == *" path=0 "* ]] && return 0; sleep 0.1
  done
}
glide() {  # glide X Y [SECONDS]: move the pointer there smoothly from where it is (logged, for the
  # ring compose_short.py draws round the pointer)
  ev pointer "${PX:-$1} ${PY:-$2} $1 $2 ${3:-0.5}"
  python3 - "$DISP" "${PX:-$1}" "${PY:-$2}" "$1" "$2" "${3:-0.5}" <<'PY'
import ctypes, sys, time
x11 = ctypes.CDLL("libX11.so.6"); xtst = ctypes.CDLL("libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
d = ctypes.c_void_p(x11.XOpenDisplay(sys.argv[1].encode()))
x0, y0, x1, y1, sec = (float(v) for v in sys.argv[2:7])
n = max(1, int(sec * 60))
for i in range(1, n + 1):
    k = i / n
    k = k * k * (3 - 2 * k)
    xtst.XTestFakeMotionEvent(d, -1, int(x0 + (x1 - x0) * k), int(y0 + (y1 - y0) * k), 0)
    x11.XFlush(d)
    time.sleep(sec / n)
x11.XCloseDisplay(d)
PY
  PX="$1"; PY="$2"
}
move_pointer() {  # move_pointer [X Y]: keys go to the window under the pointer (no window manager);
  # park it on the pane (bottom right unless told)
  python3 - "$DISP" "${1:-$((${SIZE%x*} - 10))}" "${2:-$((${SIZE#*x} - 10))}" <<'PY'
import ctypes, sys
x11 = ctypes.CDLL("libX11.so.6"); xtst = ctypes.CDLL("libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
d = ctypes.c_void_p(x11.XOpenDisplay(sys.argv[1].encode()))
xtst.XTestFakeMotionEvent(d, -1, int(sys.argv[2]), int(sys.argv[3]), 0); x11.XFlush(d); x11.XCloseDisplay(d)
PY
}
roll() {  # roll NAME [mouse]: start recording the whole display (with the pointer); waits for the first frame
  TAKE="$1"; : > "$WORK/$TAKE.events"
  ffmpeg -hide_banner -y -f x11grab -draw_mouse "$([ "${2:-}" = mouse ] && echo 1 || echo 0)" -framerate "$FPS" -video_size "$SIZE" -i "$DISP+0,0" \
    -t 90 -c:v ffv1 "$WORK/$TAKE.mkv" > "$WORK/$TAKE.ffmpeg.log" 2>&1 &
  ROLL_PID=$!
  for _ in $(seq 1 50); do grep -q " start: " "$WORK/$TAKE.ffmpeg.log" && break; sleep 0.1; done
  ev roll "$(sed -n 's/.* start: \([0-9.]*\).*/\1/p' "$WORK/$TAKE.ffmpeg.log" | head -1)"
}
cut_() {  # cut: stop recording, keep the stub log and the windows' text, write NAME.meta.json
  ev end; sleep 0.3
  kill -INT "$ROLL_PID" 2>/dev/null || true; wait "$ROLL_PID" 2>/dev/null || true
  cp "$T/stub.log" "$WORK/$TAKE.stub.log" 2>/dev/null || : > "$WORK/$TAKE.stub.log"
  k ls | python3 -c 'import json,sys
print(" ".join(str(w["id"]) for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]))' \
    | tr ' ' '\n' | while read -r id; do
        echo "=== window $id"; k get-text --match "id:$id" --extent all 2>/dev/null || true
      done > "$WORK/$TAKE.text.txt"
  k ls > "$WORK/$TAKE.ls.json" 2>/dev/null || true
  python3 - "$WORK" "$TAKE" "$FPS" "$SIZE" "$GEOM" <<'PY'
import datetime, json, os, re, sys
work, take, fps, size, geom = sys.argv[1:6]
rows = [l.rstrip("\n").split("\t", 1) for l in open(os.path.join(work, take + ".events"), encoding="utf-8")]
rolls = [a[5:].strip() for t, a in rows if a.startswith("roll ")]
roll = float(rolls[0]) if rolls and rolls[0] else float(rows[0][0])   # ffmpeg's first frame, else the start
day = datetime.datetime.fromtimestamp(roll).date()
events = []
for t, a in rows:
    kind, _, rest = a.partition(" ")
    if kind == "roll":
        continue
    e = {"t": round(float(t) - roll, 3), "kind": kind}
    if kind == "beat":
        parts = rest.split("\x1f")
        e["text"] = parts[0]
        e["keys"] = parts[1] if len(parts) > 1 else ""
    elif kind == "focus":
        nums = rest.split()
        e["x"], e["y"], e["w"], e["h"] = (int(n) for n in nums[:4])
        if len(nums) > 4:
            e["zoom"] = float(nums[4])
    else:
        e["args"] = rest
    events.append(e)
sounds = []
for line in open(os.path.join(work, take + ".stub.log"), encoding="utf-8"):
    m = re.match(r"(\d\d):(\d\d):(\d\d\.\d+) paplay --volume=(\d+) (\S+)", line)
    if not m:
        continue
    h, mi, s = int(m[1]), int(m[2]), float(m[3])
    when = datetime.datetime.combine(day, datetime.time(h, mi)) .timestamp() + s
    sounds.append({"t": round(when - roll, 3), "file": os.path.basename(m[5]), "volume": int(m[4]) / 65536})
w, h = (int(v) for v in size.split("x"))
left, top, cw, ch, cols = (int(v) for v in geom.split())
meta = {"take": take, "video": take + ".mkv", "roll_epoch": roll, "fps": int(fps), "size": [w, h],
        "cells": {"left": left, "top": top, "w": cw, "h": ch, "cols": cols}, "events": events, "sounds": sounds}
json.dump(meta, open(os.path.join(work, take + ".meta.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
print(f"{take}: {events[-1]['t']:.1f} s, {len(sounds)} sound(s): " + ", ".join(f"{s['file']}@{s['t']:.2f}" for s in sounds))
PY
}

# Take 1: four sessions at work and Nine on the floor; one finishes (Nine hops), one needs you (Nine
# climbs up to it, points and says so in its bubble, letter by letter), Ctrl+Alt+U goes there.
take_take1() {
  setup
  echo off > "$CONF/cat-talk"                 # Nine's one line comes on cue (catctl say), about the waiting tab
  a="$(first_window)"                                         # tab 1, the one on screen
  k send-text --match "id:$a" "NOWAIT=1 st title '✳ Fix the login bug'; AGENT=claude st idle"$'\n'; sleep 0.4
  shell_tab "$W/api" "AGENT=omp st title '⠋ omp: refactor the parser'" >/dev/null
  b="$(agent_tab "$W/api" "Migrate database schema")"
  c="$(agent_tab "$W/api" "Write release notes")"
  sleep 0.5
  say "$a" "  ● Reading src/auth/login.ts"; say "$a" "  ● The session cookie expires before the redirect."
  say "$a" "  ● Editing src/auth/session.ts …"
  say "$b" "  ● Planned 3 changes to db/schema.sql"
  say "$b" ""; say "$b" "  Edit db/schema.sql (add column users.last_seen)?"
  say "$b" "    1. Yes   2. Yes, and don't ask again   3. No"
  home
  state "$a" working; state "$b" working; state "$c" working
  catctl walk 120; sleep 1; cat_still; sleep 1
  geometry
  roll take1
  focus $(full_box)
  beat "Many AI coding sessions.|One window."
  sleep 2.8
  focus $(floor_box 4)
  beat "Meet Nine. It lives|on your sidebar."
  sleep 0.9; cat_move wink; sleep 2.2
  beat "One finishes: a sparkle,|and Nine hops."
  sleep 0.5; set_state "$c" done; sleep 3.0
  beat "One needs you:|Nine climbs up and says so."
  sleep 0.3; set_state "$b" blocked; sleep 0.5
  focus $(full_box)
  ev cat visit; catctl visit; sleep 0.3; cat_still
  catctl freeze                               # (no blink while it points)
  ev cat say; catctl say
  for _ in $(seq 1 80); do [ "$(catval 'bubble said')" = all ] && break; sleep 0.1; done
  sleep 1.0
  beat "Ctrl+Alt+U jumps there." "Ctrl+Alt+U"
  sleep 0.7; key ctrl+alt+u; sleep 2.2
  cut_
}

# Take 2 (light, nothing pending): Nine's eyes follow the pointer, it's dragged up the sidebar and
# walks home, and a click opens its bubble.
take_take2() {
  setup light                                 # the light theme for this take: a clean cut between takes
  agent_tab "$W/api" "Write release notes" >/dev/null
  shell_tab "$W/notes" >/dev/null
  home; sleep 1.5
  geometry
  PX=$((${SIZE%x*} - 10)); PY=$((${SIZE#*x} - 10))     # where setup parked the pointer
  roll take2 mouse
  focus $(cat_box)
  beat "Now and then, its eyes|follow your mouse."
  catctl curious 9; sleep 0.3
  glide 1040 60 0.6; sleep 0.5; glide 560 24 0.5; sleep 0.5; glide 340 30 0.4; sleep 0.6
  glide 360 440 0.6; sleep 0.6; glide 1000 300 0.6; sleep 0.6
  beat "Drag Nine anywhere."
  focus $(full_box)
  local cx cy; read -r cx cy <<< "$(catval click)"
  glide "$cx" "$cy" 0.5; sleep 0.3
  ev drag "$cx $cy 170 150"; ev pointer "$cx $cy 170 150 0.65 linear"; python3 "$REPO/scripts/xclick.py" "$DISP" "$cx" "$cy" drag 170 150 >/dev/null
  PX=170; PY=150; sleep 1.0
  glide 700 300 0.5; sleep 0.6
  beat "It sits a while,|then walks home."
  ev cat home; catctl home; sleep 0.3; cat_still; sleep 0.6
  beat "Click it: what's up,|a tip, a joke."
  read -r cx cy <<< "$(catval click)"
  glide "$cx" "$cy" 0.5; sleep 0.2; ev click "$cx $cy"; click "$cx" "$cy"
  for _ in $(seq 1 80); do [ "$(catval 'bubble said')" = all ] && break; sleep 0.1; done
  sleep 1.6
  cut_
}

# Take 3 (dark again): the settings list (Ctrl+Shift+F2): Cat is (she wears a bow; he doesn't) and
# Cat size, each applied at once while the close-up watches Nine.
take_take3() {
  setup
  one="$(first_window)"
  k send-text --match "id:$one" "NOWAIT=1 st title '✳ Fix the login bug'; AGENT=claude st idle"$'\n'; sleep 0.4
  agent_tab "$W/api" "Write release notes" >/dev/null
  shell_tab "$W/notes" >/dev/null
  home; sleep 1.5
  geometry
  roll take3
  focus $(full_box)
  beat "Every setting, one list." "Ctrl+Shift+F2"
  sleep 0.6; key ctrl+shift+F2; sleep 0.4
  focus $(settings_box)
  sleep 0.6; for _ in 1 2 3 4 5; do key Down; sleep 0.25; done; sleep 0.6
  focus $(cat_box)
  beat "Nine is a she or a he:|a bow, or none."
  sleep 0.9; key Right; sleep 1.6; key Right; sleep 1.2
  beat "Cat size: large,|medium or small."
  focus $(floor_box 3)
  sleep 0.4; key Up; sleep 0.6; key Right; sleep 1.2; key Right; sleep 1.2; key Right; sleep 1.3
  key Escape; sleep 0.6
  cut_
}

fail() { echo "$TAKE: $*" >&2; FAILED="$FAILED $TAKE"; }

trap 'tk stop' EXIT                          # the test kitty goes away however this ends
for t in $TAKES; do
  case "$t" in take1|take2|take3) "take_$t" ;; *) echo "unknown take: $t (take1 take2 take3)" >&2; exit 2 ;; esac
done
[ -z "$FAILED" ] || { echo "capture.sh: check the takes:$FAILED" >&2; exit 1; }
