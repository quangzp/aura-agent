"""X11 desktop screen tool with health checks, settle polling, and dead-click protection."""
from __future__ import annotations

import asyncio
import base64
import math
import os
import re
import shlex
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .tools import MAX_IMAGE_BYTES, _exec_timeout

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

SCREEN_WIDTH, SCREEN_HEIGHT = 1280, 800
MAX_ACTIONS, MAX_SCROLL, MAX_WAIT_SEC, DEAD_CLICK_RADIUS = 8, 10, 5, 12
HEALTH_TIMEOUT_SEC, BATCH_TIMEOUT_SEC = 35, 90
WORK_DIR = "/tmp/.screen"
LATEST_PATH = f"{WORK_DIR}/latest.png"
MARKED_PATH = f"{WORK_DIR}/marked.png"

_CLICK_TYPES = ("click", "double_click", "right_click")
_ACTION_ALLOWED: dict[str, set[str]] = {
    "click": {"type", "mark", "x", "y"},
    "double_click": {"type", "mark", "x", "y"},
    "right_click": {"type", "mark", "x", "y"},
    "type": {"type", "text", "clear", "mark", "x", "y"},
    "key": {"type", "keys"},
    "scroll": {"type", "amount", "mark", "x", "y"},
    "wait": {"type", "seconds"},
}
# xdotool type gõ các chữ hoa Latin-1 (À, Ê, Ý...) thành chữ thường; gõ riêng từng chữ này kèm Shift thì đúng.
_LATIN1_UPPER = re.compile("([\u00c0-\u00d6\u00d8-\u00de])")


def _type_args(text: str) -> str:
    parts = [p for p in _LATIN1_UPPER.split(text) if p]
    return " ".join(
        f"key --clearmodifiers shift+U{ord(p):04X}" if _LATIN1_UPPER.fullmatch(p)
        else f"type {'--args 1 ' if len(parts) > 1 else ''}--clearmodifiers --delay 20 -- {shlex.quote(p)}"
        for p in parts
    )


_ALL_KEYS = {"type", "mark", "x", "y", "text", "clear", "keys", "amount", "seconds"}
_BBOX_RE = re.compile(r"^(\d+)x(\d+)\+(\d+)\+(\d+)$")
_KEYSYM_MAP: dict[str, str] = {
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "tab": "Tab",
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
}

SCREEN_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "screen",
        "description": (
            "Thao tác trên màn hình X11 (:99, 1280x800), chờ ổn định, báo vùng đổi và trả ảnh PNG phóng to 2 lần có đánh số từng ô. "
            "Ưu tiên dùng `mark` (số trắng trên nền đỏ ngay bên trái khung ở ảnh mới nhất); "
            "chỉ dùng x, y (pixel màn hình 1280x800) khi chỗ cần thao tác không có số. Truyền [] để chỉ chụp ảnh."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "actions": {
                    "type": "array",
                    "description": "0 đến 8 thao tác tuần tự; [] để chỉ chụp màn hình.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "enum": list(_ACTION_ALLOWED)},
                            "mark": {"type": "integer", "description": "Số trắng trên nền đỏ ngay bên trái khung ở ảnh mới nhất (ưu tiên dùng; không truyền chung với x, y)."},
                            "x": {"type": "integer", "description": "Tọa độ X (0..1279 pixel màn hình 1280x800); chỉ dùng khi chỗ cần thao tác không có số `mark`."},
                            "y": {"type": "integer", "description": "Tọa độ Y (0..799 pixel màn hình 1280x800); chỉ dùng khi chỗ cần thao tác không có số `mark`."},
                            "text": {"type": "string", "description": "Chuỗi cần gõ (cho type). Kèm `mark` của ô nhập thì tự bấm vào ô đó, xóa chữ cũ rồi gõ."},
                            "clear": {"type": "boolean", "description": "Cho type: true thì xóa hết chữ cũ trong ô rồi mới gõ, false thì gõ nối vào. Mặc định true khi có `mark`, false khi không có. Không dùng ctrl+a vì nhiều phần mềm không hỗ trợ."},
                            "keys": {"type": "string", "description": "Phím xdotool như ctrl+a, Tab, Return, Enter, Esc, PageDown (cho key)."},
                            "amount": {"type": "integer", "description": "Số nấc cuộn (cho scroll), dương = xuống, tối đa 10."},
                            "seconds": {"type": "number", "description": "Số giây chờ (cho wait), tối đa 5."},
                        },
                        "required": ["type"],
                    },
                },
            },
            "required": ["actions"],
        },
    },
}

_HEALTH_SCRIPT = r"""
export DISPLAY=:99; D=/tmp/.screen; mkdir -p "$D"; rm -f "$D/health.png" "$D/import.err" "$D/xdo.err"
fail_disp() {
  local log; log=$( { tail -n 10 "$D/xvfb.log"; tail -n 5 "$D/import.err"; } 2>/dev/null | tr '\r\n\t' '   ' )
  [ -z "${log// /}" ] && log="$1"
  printf '__HEALTH__\tDISPLAY\t%s\n' "$log"; exit 0
}
XDO=$(command -v xdotool 2>/dev/null || true)
if [ -z "$XDO" ] || [ ! -s "$XDO" ] || [ ! -x "$XDO" ]; then
  printf '__HEALTH__\tMOUSE\txdotool không tồn tại hoặc tệp rỗng\n'; exit 0
fi
if ! command -v import >/dev/null 2>&1 || ! command -v compare >/dev/null 2>&1 || ! command -v convert >/dev/null 2>&1; then
  printf '__HEALTH__\tDISPLAY\tthiếu công cụ ImageMagick\n'; exit 0
fi
if ! import -window root "$D/health.png" 2>"$D/import.err" || [ ! -s "$D/health.png" ]; then
  command -v Xvfb >/dev/null 2>&1 || fail_disp "không tìm thấy Xvfb"
  rm -f "$D/xvfb.log"
  nohup Xvfb :99 -screen 0 1280x800x24 -nolisten tcp </dev/null >"$D/xvfb.log" 2>&1 &
  ok=0; i=0
  while [ "$i" -lt 40 ]; do
    if import -window root "$D/health.png" 2>"$D/import.err" && [ -s "$D/health.png" ]; then ok=1; break; fi
    sleep 0.2; i=$((i + 1))
  done
  [ "$ok" -ne 1 ] && fail_disp "Xvfb không khởi động được"
  j=0
  while [ "$j" -lt 20 ]; do
    colors=$(convert "$D/health.png" -format '%k' info: 2>/dev/null || echo 1)
    [ "${colors:-1}" -gt 1 ] 2>/dev/null && break
    sleep 0.5
    if ! import -window root "$D/health.png" 2>"$D/import.err" || [ ! -s "$D/health.png" ]; then
      fail_disp "màn hình ngừng phản hồi"
    fi
    j=$((j + 1))
  done
fi
mloc=$(xdotool getmouselocation 2>"$D/xdo.err"); rc=$?
if [ "$rc" -ne 0 ] || [[ "$mloc" != *"x:"* ]]; then
  err=$(tail -n 5 "$D/xdo.err" 2>/dev/null | tr '\r\n\t' '   ')
  [ -z "${err// /}" ] && err="exit $rc, output: ${mloc:-rỗng}"
  printf '__HEALTH__\tMOUSE\t%s\n' "$err"; exit 0
fi
rm -f "$D/health.png" "$D/import.err" "$D/xdo.err"; printf '__HEALTH__\tOK\n'
""".strip()

_BATCH_HEADER = r"""
export DISPLAY=:99; D=/tmp/.screen; mkdir -p "$D"
rm -f "$D/before.png" "$D/prev.png" "$D/cur.png" "$D/latest.png" "$D/marked.png" "$D/err"
shot() {
  local rc; import -window root "$2" 2>"$D/err"; rc=$?
  [ "$rc" -eq 0 ] && return 0
  printf '__SCR__\t%s\tERR\t%s\t%s\n' "$1" "$rc" "$(tr '\r\n\t' '   ' <"$D/err" 2>/dev/null)"; return 1
}
compare_before() {
  local raw rc px bbox
  raw=$(compare -metric AE "$D/before.png" "$D/prev.png" null: 2>&1); rc=$?
  if [ "$rc" -eq 0 ]; then px=0
  elif [ "$rc" -eq 1 ]; then px=$(printf '%s\n' "$raw" | awk 'NF{v=$1} END{printf "%.0f", v+0}')
  else printf '__SCR__\t%s\tERR\t%s\t%s\n' "$1" "$rc" "$(printf '%s' "$raw" | tr '\r\n\t' '   ')"; return 1; fi
  if [ "${px:-0}" -ge 30 ] 2>/dev/null; then
    bbox=$(convert "$D/before.png" "$D/prev.png" -alpha off -compose Difference -composite -alpha off -bordercolor black -border 1 -format '%@' info: 2>/dev/null)
    printf '__SCR__\t%s\tCHANGED\t%s\n' "$1" "$bbox"
  else printf '__SCR__\t%s\tUNCHANGED\n' "$1"; fi
  mv -f "$D/prev.png" "$D/before.png"
}
settle_and_diff() {
  local i=0; sleep 0.3; shot "$1" "$D/prev.png" || return 1
  while [ "$i" -lt 8 ]; do
    sleep 0.2; shot "$1" "$D/cur.png" || return 1
    compare -metric AE "$D/prev.png" "$D/cur.png" null: >/dev/null 2>&1 && break
    mv -f "$D/cur.png" "$D/prev.png"; i=$((i + 1))
  done
  rm -f "$D/cur.png"; compare_before "$1"
}
do_xdo() {
  local idx="$1" rc; shift; "$@" >/dev/null 2>"$D/err"; rc=$?
  if [ "$rc" -ne 0 ]; then
    printf '__SCR__\t%s\tERR\t%s\t%s\n' "$idx" "$rc" "$(tr '\r\n\t' '   ' <"$D/err" 2>/dev/null)"; return 1
  fi
  settle_and_diff "$idx"
}
wait_and_diff() { sleep "$2"; shot "$1" "$D/prev.png" || return 1; compare_before "$1"; }
""".strip()

_MARK_SCRIPT = r"""
cc() { convert "$1" -define connected-components:verbose=true -connected-components "$2" null: | awk 'NR>1{split($2,a,/[x+]/);print a[1],a[2],a[3],a[4],($NF ~ /255/)}'; }
mark_latest() {
  local S=2 ok=0
  rm -f "$D/marked.png" "$D/m_e.png" "$D/m_l.png" "$D/m_t.png" "$D/m_b.txt" "$D/m_d.txt"
  if convert "$D/latest.png" -colorspace Gray -morphology EdgeOut Diamond:1 -threshold 6% "$D/m_e.png" 2>/dev/null &&
     convert "$D/m_e.png" \( +clone -morphology Open Rectangle:45x1 \) \( "$D/m_e.png" -morphology Open Rectangle:1x20 \) -delete 0 -compose Lighten -composite "$D/m_l.png" 2>/dev/null &&
     convert "$D/m_e.png" "$D/m_l.png" -compose MinusSrc -composite -threshold 50% -morphology Close Rectangle:9x1 "$D/m_t.png" 2>/dev/null &&
     { cc "$D/m_e.png" 4 | awk '!$5&&$1>=14&&$2>=12&&$1<=400&&$2<=60{print $1,$2,$3,$4}'; cc "$D/m_t.png" 8 | awk '$5&&$1>=6&&$2>=5&&$1<=500&&$2<=60&&$1*$2>=50{print $1,$2,$3,$4}'; } |
       awk '{cx=$3+$1/2;cy=$4+$2/2;for(i=1;i<=n;i++)if((cx-X[i])^2<400&&(cy-Y[i])^2<81)next;n++;X[n]=cx;Y[n]=cy;print int(cy/12),$0}' | sort -k1n -k4n | cut -d' ' -f2- > "$D/m_b.txt" &&
     awk -v S=$S '{x=$3*S;y=$4*S;w=$1*S;h=$2*S;tw=length(NR)*9+3;tx=x-tw;if(tx<0)tx=0;printf "fill none stroke red stroke-width 1 rectangle %d,%d %d,%d\nstroke none fill red rectangle %d,%d %d,%d fill white font-size 15 text %d,%d \"%d\"\n",x,y,x+w,y+h,tx,y+h/2-8,tx+tw,y+h/2+8,tx+1,y+h/2+6,NR}' "$D/m_b.txt" > "$D/m_d.txt" &&
     { if [ -s "$D/m_d.txt" ]; then convert "$D/latest.png" -resize ${S}00% -draw "$(cat "$D/m_d.txt")" "$D/marked.png" 2>/dev/null; else convert "$D/latest.png" -resize ${S}00% "$D/marked.png" 2>/dev/null; fi; } &&
     [ -s "$D/marked.png" ]; then
    awk '{print "__MARK__\t" NR,$3,$4,$1,$2}' "$D/m_b.txt"
    ok=1
  fi
  rm -f "$D/m_e.png" "$D/m_l.png" "$D/m_t.png" "$D/m_b.txt" "$D/m_d.txt"
  [ "$ok" -eq 1 ] || { rm -f "$D/marked.png"; printf '__MARK_FAIL__\n'; }
}
""".strip()


@dataclass
class ScreenState:
    """Per-task X11 display check status, mark map, consecutive unchanged click points, and finish flag."""

    checked: bool = False
    dead_clicks: list[tuple[int, int]] = field(default_factory=list)
    marks: dict[int, tuple[int, int]] = field(default_factory=dict)
    finish_checked: bool = False


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _valid_coord(x: Any, y: Any) -> bool:
    return _is_int(x) and _is_int(y) and 0 <= x < SCREEN_WIDTH and 0 <= y < SCREEN_HEIGHT


def _fmt_sec(seconds: float) -> str:
    return f"{seconds:.3f}".rstrip("0").rstrip(".")


def _last_lines(text: str, limit: int = 5) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-limit:]) if lines else "lỗi không xác định"


def _normalize_keys(raw: str) -> str:
    return " ".join(
        "+".join(_KEYSYM_MAP.get(part.lower(), part) for part in token.split("+"))
        for token in raw.split()
    )


def _resolve_pos(
    idx: int,
    atype: str,
    item: dict[str, Any],
    marks: dict[int, tuple[int, int]],
    *,
    required: bool,
) -> tuple[tuple[int | None, int | None, int | None], str | None]:
    mark, x, y = item.get("mark"), item.get("x"), item.get("y")
    has_mark, has_xy = mark is not None, x is not None or y is not None
    if (has_mark and has_xy) or (required and not has_mark and not has_xy):
        return (None, None, None), f"Error (screen): hành động {idx} ({atype}) cần `mark` hoặc cặp x, y (chỉ một trong hai)."
    if has_mark:
        if not _is_int(mark):
            return (None, None, None), f"Error (screen): hành động {idx} ({atype}) cần số nguyên `mark`."
        if mark not in marks:
            return (None, None, None), f"Error (screen): không có ô số {mark} trên ảnh mới nhất. Nhìn lại ảnh rồi chọn số khác."
        rx, ry = marks[mark]
        return (rx, ry, mark), None
    if has_xy:
        if not _valid_coord(x, y):
            msg = (
                f"Error (screen): hành động {idx} ({atype}) cần tọa độ nguyên x (0..1279), y (0..799)."
                if required
                else f"Error (screen): hành động {idx} ({atype}) cần cặp tọa độ hợp lệ nếu có."
            )
            return (None, None, None), msg
        return (x, y, None), None
    return (None, None, None), None


def _validate_actions(
    args: dict[str, Any], marks: dict[int, tuple[int, int]]
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if extra := sorted(set(args) - {"actions"}):
        return None, f"Error (screen): tham số không hợp lệ: {', '.join(extra)}"
    raw = args.get("actions")
    if not isinstance(raw, list) or len(raw) > MAX_ACTIONS:
        return None, f"Error (screen): `actions` phải là mảng tối đa {MAX_ACTIONS} thao tác."
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            return None, f"Error (screen): hành động {idx} phải là object."
        if bad := sorted(set(item) - _ALL_KEYS):
            return None, f"Error (screen): hành động {idx} có tham số lạ: {', '.join(bad)}"
        atype = item.get("type")
        if not isinstance(atype, str) or atype not in _ACTION_ALLOWED:
            return None, f"Error (screen): hành động {idx} có `type` không hợp lệ. `type` chỉ nhận: {', '.join(_ACTION_ALLOWED)}. Muốn gõ chữ vào ô số 5: {{\"type\": \"type\", \"mark\": 5, \"text\": \"chữ cần gõ\"}}."
        if bad_t := sorted({k for k, v in item.items() if v is not None} - _ACTION_ALLOWED[atype]):
            return None, f"Error (screen): hành động {idx} ({atype}) không nhận: {', '.join(bad_t)}"
        if atype in _CLICK_TYPES:
            (x, y, mark), pos_err = _resolve_pos(idx, atype, item, marks, required=True)
            if pos_err is not None:
                return None, pos_err
            parsed.append({"type": atype, "x": x, "y": y, "mark": mark})
        elif atype == "type":
            if not isinstance(text := item.get("text"), str) or not text:
                return None, f"Error (screen): hành động {idx} (type) thiếu chuỗi `text`."
            if not isinstance(clear := item.get("clear"), bool | None):
                return None, f"Error (screen): hành động {idx} (type) cần `clear` là true hoặc false."
            (x, y, mark), pos_err = _resolve_pos(idx, atype, item, marks, required=False)
            if pos_err is not None:
                return None, pos_err
            if clear is None:
                clear = x is not None
            parsed.append({"type": "type", "text": text, "clear": clear, "x": x, "y": y, "mark": mark})
        elif atype == "key":
            if not isinstance(keys := item.get("keys"), str) or not keys.strip():
                return None, f"Error (screen): hành động {idx} (key) thiếu chuỗi `keys`."
            parsed.append({"type": "key", "keys": _normalize_keys(keys)})
        elif atype == "scroll":
            amount = item.get("amount")
            if not _is_int(amount) or amount == 0:
                return None, f"Error (screen): hành động {idx} (scroll) cần `amount` nguyên khác 0."
            (x, y, mark), pos_err = _resolve_pos(idx, atype, item, marks, required=False)
            if pos_err is not None:
                return None, pos_err
            parsed.append({"type": "scroll", "amount": max(-MAX_SCROLL, min(MAX_SCROLL, amount)), "x": x, "y": y, "mark": mark})
        else:
            sec = item.get("seconds")
            if isinstance(sec, bool) or not isinstance(sec, (int, float)) or not math.isfinite(sec) or not (0 < sec <= MAX_WAIT_SEC):
                return None, f"Error (screen): hành động {idx} (wait) cần `seconds` trong (0, {MAX_WAIT_SEC}]."
            parsed.append({"type": "wait", "seconds": float(sec)})
    return parsed, None


def _format_pos(act: dict[str, Any]) -> str:
    return f"#{act['mark']} ({act['x']},{act['y']})" if act.get("mark") is not None else f"({act['x']},{act['y']})"


def _action_detail(act: dict[str, Any]) -> str:
    t = act["type"]
    if t in _CLICK_TYPES:
        return _format_pos(act)
    if t == "type":
        text = act["text"]
        return (f"{_format_pos(act)} " if act["x"] is not None else "") + ("(xóa chữ cũ) " if act["clear"] else "") + repr(text if len(text) <= 60 else text[:60] + "…")
    if t == "key":
        return act["keys"]
    if t == "scroll":
        return f"{act['amount']:+d}" + (f" {_format_pos(act)}" if act["x"] is not None else "")
    return f"{_fmt_sec(act['seconds'])}s"


def _action_cmd(idx: int, act: dict[str, Any]) -> str:
    t = act["type"]
    if t == "click":
        return f"do_xdo {idx} xdotool mousemove {act['x']} {act['y']} click --clearmodifiers 1 || return 1"
    if t == "double_click":
        return f"do_xdo {idx} xdotool mousemove {act['x']} {act['y']} click --clearmodifiers --repeat 2 --delay 80 1 || return 1"
    if t == "right_click":
        return f"do_xdo {idx} xdotool mousemove {act['x']} {act['y']} click --clearmodifiers 3 || return 1"
    if t == "type":
        # Ctrl+A trong Tk chỉ đưa con trỏ về đầu dòng, không chọn hết chữ.
        erase = "key --clearmodifiers End shift+Home BackSpace " if act["clear"] else ""
        focus = f"mousemove {act['x']} {act['y']} click --clearmodifiers 1 sleep 0.2 " if act["x"] is not None else ""
        return f"do_xdo {idx} xdotool {focus}{erase}{_type_args(act['text'])} || return 1"
    if t == "key":
        return f"do_xdo {idx} xdotool key --clearmodifiers -- {' '.join(shlex.quote(k) for k in act['keys'].split())} || return 1"
    if t == "scroll":
        btn = 5 if act["amount"] > 0 else 4
        move = f"mousemove {act['x']} {act['y']} " if act["x"] is not None else ""
        return f"do_xdo {idx} xdotool {move}click --clearmodifiers --repeat {abs(act['amount'])} {btn} || return 1"
    return f"wait_and_diff {idx} {_fmt_sec(act['seconds'])} || return 1"


def _build_batch_script(actions: list[dict[str, Any]]) -> str:
    if not actions:
        return (
            f"export DISPLAY=:99; D={WORK_DIR}; mkdir -p \"$D\"\n"
            'rm -f "$D/before.png" "$D/prev.png" "$D/cur.png" "$D/latest.png" "$D/marked.png" "$D/err"\n'
            'if ! import -window root "$D/latest.png" 2>"$D/err"; then tail -n 5 "$D/err" >&2; rm -f "$D/err"; exit 1; fi\n'
            'rm -f "$D/err"\n'
            f"{_MARK_SCRIPT}\n"
            "mark_latest"
        )
    steps = "\n".join(f"  {_action_cmd(i, act)}" for i, act in enumerate(actions, 1))
    return (
        f"{_BATCH_HEADER}\n"
        f"{_MARK_SCRIPT}\n"
        f'run_actions() {{\n  shot 0 "$D/before.png" || return 1\n{steps}\n}}\n'
        "failed=0; run_actions || failed=1\n"
        'if [ "$failed" -eq 0 ] && [ -f "$D/before.png" ]; then mv -f "$D/before.png" "$D/latest.png"\n'
        'else import -window root "$D/latest.png" >/dev/null 2>&1 || mv -f "$D/before.png" "$D/latest.png" 2>/dev/null || true; fi\n'
        'if [ -s "$D/latest.png" ]; then mark_latest; fi\n'
        'rm -f "$D/before.png" "$D/prev.png" "$D/cur.png" "$D/err"'
    )


def _parse_bbox(raw: str) -> tuple[int, int, int, int]:
    if not (m := _BBOX_RE.match(raw.strip())):
        return 0, 0, SCREEN_WIDTH - 1, SCREEN_HEIGHT - 1
    w, h, x, y = (int(g) for g in m.groups())
    x1, y1 = max(0, min(SCREEN_WIDTH - 1, x - 1)), max(0, min(SCREEN_HEIGHT - 1, y - 1))
    return x1, y1, max(x1, min(SCREEN_WIDTH - 1, x1 + w - 1)), max(y1, min(SCREEN_HEIGHT - 1, y1 + h - 1))


def _parse_batch_output(stdout: str, actions: list[dict[str, Any]], state: ScreenState) -> tuple[list[str], str | None]:
    lines: list[str] = []
    for raw_line in stdout.splitlines():
        if not raw_line.startswith("__SCR__\t"):
            continue
        parts = raw_line.split("\t", 4)
        if len(parts) < 3 or not parts[1].isdigit():
            continue
        idx, kind = int(parts[1]), parts[2]
        if idx == 0 and kind == "ERR":
            reason = parts[4].strip() if len(parts) > 4 and parts[4].strip() else f"exit {parts[3]}"
            return [], f"Error (screen): màn hình :99 không phản hồi ({reason})."
        if not (1 <= idx <= len(actions)):
            continue
        act = actions[idx - 1]
        detail = _action_detail(act)
        if kind == "CHANGED":
            x1, y1, x2, y2 = _parse_bbox(parts[3] if len(parts) > 3 else "")
            state.dead_clicks.clear()
            lines.append(f"{idx}. {act['type']} {detail}: màn hình đổi ở vùng ({x1},{y1})-({x2},{y2})")
        elif kind == "UNCHANGED":
            if act["type"] in _CLICK_TYPES:
                state.dead_clicks.append((act["x"], act["y"]))
            lines.append(f"{idx}. {act['type']} {detail}: màn hình KHÔNG đổi")
        elif kind == "ERR":
            code = parts[3] if len(parts) > 3 else "1"
            stderr = parts[4].strip() if len(parts) > 4 else ""
            lines.append(f"{idx}. {act['type']} {detail}: LỖI (exit {code})" + (f" {stderr}" if stderr else ""))
    return lines, None


def _parse_marks(stdout: str) -> tuple[dict[int, tuple[int, int]], bool]:
    marks: dict[int, tuple[int, int]] = {}
    mark_failed = False
    for raw_line in stdout.splitlines():
        if raw_line == "__MARK_FAIL__":
            mark_failed = True
            continue
        if not raw_line.startswith("__MARK__\t"):
            continue
        parts = raw_line[len("__MARK__\t") :].split()
        if len(parts) != 5:
            continue
        try:
            n, x, y, w, h = (int(p) for p in parts)
        except ValueError:
            continue
        marks[n] = (x + w // 2, y + h // 2)
    return marks, mark_failed


async def _check_health(environment: BaseEnvironment, deadline: float) -> str | None:
    if (timeout := _exec_timeout(HEALTH_TIMEOUT_SEC, deadline)) is None:
        return "Error (screen): đã hết thời gian thực hiện."
    res = await environment.exec(f"bash -c {shlex.quote(_HEALTH_SCRIPT)}", timeout_sec=timeout)
    for line in (res.stdout or "").splitlines():
        if line.startswith("__HEALTH__\t"):
            parts = line.split("\t", 2)
            kind = parts[1] if len(parts) > 1 else ""
            if kind == "OK":
                return None
            reason = parts[2].strip() if len(parts) > 2 and parts[2].strip() else "lỗi không xác định"
            if kind == "MOUSE":
                return f"Error (screen): công cụ chuột xdotool không hoạt động trong container ({reason})."
            return f"Error (screen): màn hình :99 không phản hồi ({reason})."
    return f"Error (screen): màn hình :99 không phản hồi ({_last_lines(res.stderr or res.stdout or f'exit {res.return_code}')})."


async def _download_png(
    environment: BaseEnvironment, remote_path: str, deadline: float, *, allow_fallback: bool = False
) -> tuple[bytes | None, str | None]:
    if (rem := deadline - time.monotonic()) <= 0:
        return None, "Error (screen): đã hết thời gian thực hiện."
    fd, tmp_name = tempfile.mkstemp(prefix="vnpt_scr_", suffix=".png")
    tmp_path = Path(tmp_name)
    try:
        os.close(fd)
        try:
            await asyncio.wait_for(environment.download_file(remote_path, tmp_path), timeout=rem)
        except asyncio.TimeoutError:
            return None, "Error (screen): đã hết thời gian thực hiện."
        except Exception:
            if allow_fallback:
                return None, None
            raise
        if (size := tmp_path.stat().st_size) > MAX_IMAGE_BYTES:
            return None, None if allow_fallback else f"Error (screen): ảnh chụp vượt quá 4 MB ({size} bytes)."
        data = tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None, None if allow_fallback else "Error (screen): không đọc được ảnh PNG màn hình."
    return data, None


async def _fetch_screen_image(
    environment: BaseEnvironment,
    deadline: float,
    state: ScreenState,
    parsed_marks: dict[int, tuple[int, int]],
    mark_failed: bool,
) -> tuple[bytes | None, bool, str | None]:
    if not mark_failed:
        data, err = await _download_png(environment, MARKED_PATH, deadline, allow_fallback=True)
        if err is not None:
            return None, False, err
        if data is not None:
            state.marks = parsed_marks
            return data, True, None
    data, err = await _download_png(environment, LATEST_PATH, deadline)
    if err is not None:
        return None, False, err
    state.marks.clear()
    return data, False, None


async def run_screen(
    args: dict[str, Any], environment: BaseEnvironment, deadline: float, state: ScreenState
) -> tuple[str | list[dict[str, Any]], bool]:
    """Validate, verify display/mouse once, run a batch of X11 actions, and return annotated PNG."""
    actions, err = _validate_actions(args, state.marks)
    if err is not None or actions is None:
        return err or "Error (screen): tham số không hợp lệ.", False
    refusal: str | None = None
    for act in actions:
        if act["type"] in _CLICK_TYPES:
            x, y = act["x"], act["y"]
            if sum(1 for px, py in state.dead_clicks if abs(px - x) <= DEAD_CLICK_RADIUS and abs(py - y) <= DEAD_CLICK_RADIUS) >= 2:
                refusal = f"Error (screen): đã bấm quanh ({x},{y}) 2 lần mà màn hình không đổi. Chọn vị trí khác hẳn hoặc dùng bàn phím."
                break
    if not state.checked:
        if health_err := await _check_health(environment, deadline):
            return health_err, False
        state.checked = True
    if (timeout := _exec_timeout(BATCH_TIMEOUT_SEC, deadline)) is None:
        return "Error (screen): đã hết thời gian thực hiện.", False
    exec_actions = [] if refusal is not None else actions
    res = await environment.exec(f"bash -c {shlex.quote(_build_batch_script(exec_actions))}", timeout_sec=timeout)
    if not exec_actions:
        if res.return_code != 0:
            return refusal or f"Error (screen): màn hình :99 không phản hồi ({_last_lines(res.stderr or res.stdout or f'exit {res.return_code}')}).", False
        lines: list[str] = []
    else:
        lines, init_err = _parse_batch_output(res.stdout or "", exec_actions, state)
        if init_err is not None:
            return init_err, False
        if not lines:
            return f"Error (screen): màn hình :99 không phản hồi ({_last_lines(res.stderr or res.stdout or f'exit {res.return_code}')}).", False
    parsed_marks, mark_failed = _parse_marks(res.stdout or "")
    data, used_marked, img_err = await _fetch_screen_image(environment, deadline, state, parsed_marks, mark_failed)
    if img_err is not None or data is None:
        return refusal or img_err or "Error (screen): không đọc được ảnh PNG màn hình.", False
    if refusal is not None:
        report = refusal
    else:
        if not exec_actions:
            report = "Ảnh chụp màn hình, phóng to 2 lần, có đánh số từng ô." if used_marked else "Ảnh chụp màn hình 1280x800."
        else:
            report = "\n".join(lines)
        if (n_dead := len(state.dead_clicks)) >= 3:
            report += f"\nĐã {n_dead} lần bấm không có tác dụng. Nhìn lại ảnh mới, chọn ô số khác, hoặc dùng bàn phím (Tab, Enter, mũi tên, ctrl+Tab)."
    b64 = base64.b64encode(data).decode("ascii")
    return [{"type": "text", "text": report}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}], False
