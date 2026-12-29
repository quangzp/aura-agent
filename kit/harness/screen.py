"""X11 and HTTP desktop screen tool with health checks, settle polling, and dead-click protection."""
from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import shlex
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .tools import MAX_IMAGE_BYTES, _exec_timeout

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

SCREEN_WIDTH, SCREEN_HEIGHT = 1280, 800
HTTP_HEIGHT = 720
# Thang tọa độ trao đổi với model. v-flash luôn trả tọa độ theo phần nghìn dù mô tả công cụ ghi pixel, nên dùng hẳn thang này.
COORD_MAX = 1000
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
_HTTP_KEY_MAP: dict[str, str] = {
    "return": "enter",
    "escape": "esc",
    "prior": "pageup",
    "page_up": "pageup",
    "next": "pagedown",
    "page_down": "pagedown",
    "plus": "+",
}
# Đóng tab cuối là mất luôn phiên đã đăng nhập, không mở lại được.
_HTTP_CLOSE_KEYS = {"ctrl+w", "ctrl+shift+w", "ctrl+f4", "alt+f4", "ctrl+q", "ctrl+shift+q"}


SCREEN_READ_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "screen_read",
        "description": (
            "Mở và đọc hết nhiều trang trong MỘT lần gọi: code lần lượt bấm từng ô số, cuộn tới cuối, chép chữ rồi quay lại danh sách. Dùng thay cho tự bấm và cuộn từng trang bằng `screen`. "
            "Ví dụ có 3 đơn cần xét: gọi một lần với ô số của cả 3 đơn và của từng khách trong 3 đơn đó. Chữ đọc được giữ lại tới cuối bài."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "marks": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Ô số của mọi LIÊN KẾT mở trang hoặc tệp cần đọc, theo ảnh mới nhất, tối đa 12. [] là đọc trọn trang đang hiện. Không đưa nút làm thay đổi dữ liệu.",
                }
            },
            "required": ["marks"],
        },
    },
}


def screen_tool(http: bool = False) -> dict[str, Any]:
    """Tạo schema công cụ `screen` theo màn hình HTTP (1280x720) hoặc X11 (1280x800)."""
    h = HTTP_HEIGHT if http else SCREEN_HEIGHT
    where = "số trắng ở ngay trên góc trái của khung, cùng màu với khung, trong" if http else "số trắng trên nền đỏ ngay bên trái khung ở"
    head = f"màn hình desktop ảo (1280x{h})" if http else f"màn hình X11 (:99, 1280x{h})"
    clear_note = "" if http else " Không dùng ctrl+a vì nhiều phần mềm không hỗ trợ."
    keys_desc = (
        "Tổ hợp phím như ctrl+a, ctrl+w, ctrl+plus, Tab, enter, esc, pagedown (cho key)."
        if http
        else "Phím xdotool như ctrl+a, Tab, Return, Enter, Esc, PageDown (cho key)."
    )
    return {
        "type": "function",
        "function": {
            "name": "screen",
            "description": (
                f"Thao tác trên {head}, chờ ổn định, báo vùng đổi và trả ảnh PNG phóng to 2 lần có đánh số từng ô. "
                f"Ưu tiên dùng `mark` ({where} ảnh mới nhất); "
                f"chỉ dùng x, y khi chỗ cần thao tác không có số; x, y tính theo thang 0..{COORD_MAX} của ảnh, không phải pixel: góc trên trái là (0, 0), góc dưới phải là ({COORD_MAX}, {COORD_MAX}). Truyền [] để chỉ chụp ảnh."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "commit": {
                        "type": ["object", "null"],
                        "description": (
                            "Điền TRƯỚC `actions`. Lần gọi này có bấm nút ghi nhận (duyệt, từ chối, gửi, lưu, xác nhận) thì chép từ ảnh mới nhất mọi ô chọn, ô nhập đi kèm nút đó; "
                            "không bấm nút loại này thì để null. Có ô nào đang hiện khác giá trị cần có thì công cụ sẽ không bấm."
                        ),
                        "properties": {
                            "item": {"type": "string", "description": "Mã của mục sắp được ghi nhận (số phiếu, số đơn, mã khách...), chép đúng từ ảnh."},
                            "button": {"type": "string", "description": "Chữ trên nút sắp bấm."},
                            "rule": {"type": "string", "description": "Câu trong đề hoặc quy chế cho phép làm đúng việc này với đúng mục này."},
                            "fields": {
                                "type": "array",
                                "description": "Các ô đi kèm nút, kể cả ô chọn đang để giá trị có sẵn; [] nếu không có ô nào.",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string", "description": "Tên ô."},
                                        "shown": {"type": "string", "description": "Giá trị ĐANG hiện trong ô trên ảnh mới nhất, chép đúng như ảnh, không phải giá trị bạn định chọn."},
                                        "needed": {"type": "string", "description": "Giá trị phải có khi bấm nút này; để trống nếu nút này không dùng tới ô đó."},
                                    },
                                    "required": ["name", "shown", "needed"],
                                },
                            },
                        },
                        "required": ["item", "button", "fields"],
                    },
                    "actions": {
                        "type": "array",
                        "description": "0 đến 8 thao tác tuần tự; [] để chỉ chụp màn hình.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {"type": "string", "enum": list(_ACTION_ALLOWED)},
                                "mark": {"type": "integer", "description": f"{where[0].upper()}{where[1:]} ảnh mới nhất (ưu tiên dùng; không truyền chung với x, y)."},
                                "x": {"type": "integer", "description": f"Vị trí ngang theo thang 0..{COORD_MAX}: 0 là mép trái ảnh, {COORD_MAX} là mép phải; chỉ dùng khi chỗ cần thao tác không có số `mark`."},
                                "y": {"type": "integer", "description": f"Vị trí dọc theo thang 0..{COORD_MAX}: 0 là mép trên ảnh, {COORD_MAX} là mép dưới; chỉ dùng khi chỗ cần thao tác không có số `mark`."},
                                "text": {"type": "string", "description": "Chuỗi cần gõ (cho type). Kèm `mark` của ô nhập thì tự bấm vào ô đó, xóa chữ cũ rồi gõ."},
                                "clear": {"type": "boolean", "description": f"Cho type: true thì xóa hết chữ cũ trong ô rồi mới gõ, false thì gõ nối vào. Mặc định true khi có `mark`, false khi không có.{clear_note}"},
                                "keys": {"type": "string", "description": keys_desc},
                                "amount": {"type": "integer", "description": "Số nấc cuộn (cho scroll), dương = xuống, tối đa 10."},
                                "seconds": {"type": "number", "description": "Số giây chờ (cho wait), tối đa 5."},
                            },
                            "required": ["type"],
                        },
                    },
                },
                "required": ["commit", "actions"],
            },
        },
    }


SCREEN_TOOL: dict[str, Any] = screen_tool(False)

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

_X11_GRAB = r"""
export DISPLAY=:99; D=/tmp/.screen; mkdir -p "$D"
grab() { import -window root "$1" 2>"$D/err"; }
""".strip()

_HTTP_GRAB = r"""
D=/tmp/.screen; mkdir -p "$D"
TOKEN=$(tr -d ' \t\r\n' </app/.gui_token 2>/dev/null || true)
grab() {
  [ -n "$TOKEN" ] || { printf 'không đọc được /app/.gui_token\n' >"$D/err"; return 1; }
  if ! curl -fsS -m 10 -H "Authorization: Bearer $TOKEN" -o "$1" http://gui.local:8000/v1/screenshot 2>"$D/err" ||
     [ ! -s "$1" ] || ! convert "$1" -format '%w' info: >/dev/null 2>>"$D/err"; then
    [ -s "$D/err" ] || printf 'kết quả không phải ảnh hợp lệ\n' >"$D/err"
    rm -f "$1"; return 1
  fi
}
""".strip()

_HTTP_HEALTH_SCRIPT = f"""
{_HTTP_GRAB}
rm -f "$D/health.png" "$D/err"
if [ -z "$TOKEN" ]; then printf '__HEALTH__\\tTOKEN\\n'; exit 0; fi
if ! grab "$D/health.png"; then
  err=$(tail -n 5 "$D/err" 2>/dev/null | tr '\\r\\n\\t' '   ')
  [ -z "${{err// /}}" ] && err="lỗi không xác định"
  rm -f "$D/health.png" "$D/err"
  printf '__HEALTH__\\tDISPLAY\\t%s\\n' "$err"; exit 0
fi
rm -f "$D/health.png" "$D/err"; printf '__HEALTH__\\tOK\\n'
""".strip()

_SHARED_BATCH = r"""
rm -f "$D/before.png" "$D/prev.png" "$D/cur.png" "$D/latest.png" "$D/marked.png" "$D/err"
shot() {
  local rc; grab "$2"; rc=$?
  [ "$rc" -eq 0 ] && return 0
  printf '__SCR__\t%s\tERR\t%s\t%s\n' "$1" "$rc" "$(tr '\r\n\t' '   ' <"$D/err" 2>/dev/null)"; return 1
}
compare_before() {
  local raw rc px bbox a="$D/before.png" b="$D/prev.png"
  raw=$(compare -metric AE "$D/before.png" "$D/prev.png" null: 2>&1); rc=$?
  if [ "$rc" -eq 0 ]; then px=0
  elif [ "$rc" -eq 1 ]; then px=$(printf '%s\n' "$raw" | awk 'NF{v=$1} END{printf "%.0f", v+0}')
  else printf '__SCR__\t%s\tERR\t%s\t%s\n' "$1" "$rc" "$(printf '%s' "$raw" | tr '\r\n\t' '   ')"; return 1; fi
  # Con trỏ chuột cũng nằm trong ảnh: che chỗ cũ và chỗ mới của nó để không tính là màn hình đổi.
  if [ -n "$CUR" ] && [ "${px:-0}" -ge 30 ]; then
    local old m="" p; old=$(cat "$D/cursor" 2>/dev/null || echo 640 360)
    for p in "$old" "$CUR"; do m="$m$(echo "$p" | awk '{printf "rectangle %d,%d %d,%d ",$1-8,$2-11,$1+15,$2+24}')"; done
    echo "$CUR" >"$D/cursor"
    convert "$D/before.png" -fill black -draw "$m" "$D/ma.png"; convert "$D/prev.png" -fill black -draw "$m" "$D/mb.png"
    a="$D/ma.png"; b="$D/mb.png"
    px=$(compare -metric AE "$a" "$b" null: 2>&1 | awk 'NF{v=$1} END{printf "%.0f", v+0}')
  fi
  if [ "${px:-0}" -ge 30 ] 2>/dev/null; then
    bbox=$(convert "$a" "$b" -alpha off -compose Difference -composite -alpha off -bordercolor black -border 1 -format '%@' info: 2>/dev/null)
    printf '__SCR__\t%s\tCHANGED\t%s\n' "$1" "$bbox"
  else printf '__SCR__\t%s\tUNCHANGED\n' "$1"; fi
  rm -f "$D/ma.png" "$D/mb.png"; mv -f "$D/prev.png" "$D/before.png"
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
wait_and_diff() { sleep "$2"; shot "$1" "$D/prev.png" || return 1; compare_before "$1"; }
""".strip()

_XDO_FN = r"""
do_xdo() {
  local idx="$1" rc; shift; "$@" >/dev/null 2>"$D/err"; rc=$?
  if [ "$rc" -ne 0 ]; then
    printf '__SCR__\t%s\tERR\t%s\t%s\n' "$idx" "$rc" "$(tr '\r\n\t' '   ' <"$D/err" 2>/dev/null)"; return 1
  fi
  settle_and_diff "$idx"
}
""".strip()

# Khi Chromium ở trên cùng: không đánh số thanh tab, thanh cuộn và nút của trình duyệt vì model hay bấm nhầm.
# Nhận Chromium theo màu dải tab ở mép trên; phần mềm khác (LibreOffice...) thì đánh số cả menu và mép phải.
# Nhiều liên kết trên một dòng (menu, số trang) bị gộp thành một ô; tách riêng theo nét gạch chân màu xanh hoặc tím (kênh xanh dương hơn hẳn kênh đỏ).
_HTTP_LINKS = r"""
HTTP_MARKS=1
probe() {
  BROWSER=$(convert "$D/latest.png" -crop 1280x4+0+0 +repage -scale '1x1!' -format '%[fx:abs(r-0.827)<0.04&&abs(g-0.89)<0.04&&abs(b-0.992)<0.04]' info: 2>/dev/null)
  [ "$BROWSER" = 1 ] || BROWSER=0
  printf '__SCREEN__\t%s\t%s\n' "$BROWSER" "$(sig 1280x606+0+86)"
}
links() {
  convert \( "$D/latest.png" -channel B -separate +channel \) \( "$D/latest.png" -channel R -separate +channel \) -compose MinusSrc -composite -threshold 20% -morphology Open Rectangle:6x1 -morphology Close Rectangle:5x9 "$D/m_k.png" 2>/dev/null &&
    cc "$D/m_k.png" 8 | awk -v B="$BROWSER" '$5&&$1>=6&&$1<=500&&$2<=20&&(!B||$4>=86){b=$4+$2;print $1,17,$3,b-16,1}'
  rm -f "$D/m_k.png"
}
""".strip()

_HTTP_FN = r"""
post_http() {
  local idx="$1" body="$2" resp rc msg
  [ -n "$TOKEN" ] || { printf '__SCR__\t%s\tERR\t1\tkhông đọc được /app/.gui_token\n' "$idx"; return 1; }
  resp=$(curl -sS -m 10 -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "$body" http://gui.local:8000/v1/action 2>"$D/err"); rc=$?
  if [ "$rc" -ne 0 ]; then
    printf '__SCR__\t%s\tERR\t%s\t%s\n' "$idx" "$rc" "$(tr '\r\n\t' '   ' <"$D/err" 2>/dev/null)"; return 1
  fi
  msg=$(python3 -c 'import json,sys
try: d=json.load(sys.stdin)
except Exception as e: print(f"invalid json: {e}"); sys.exit(1)
if isinstance(d,dict) and d.get("ok") is True: sys.exit(0)
err=d.get("error") if isinstance(d,dict) else None
print(err.get("message") or err.get("code") or json.dumps(d,ensure_ascii=False) if isinstance(err,dict) else json.dumps(d,ensure_ascii=False))
sys.exit(1)' <<<"$resp" 2>/dev/null); rc=$?
  if [ "$rc" -ne 0 ]; then
    printf '__SCR__\t%s\tERR\t%s\t%s\n' "$idx" "$rc" "$(printf '%s' "$msg" | tr '\r\n\t' '   ')"; return 1
  fi
}
do_http() {
  local idx="$1" body; shift
  for body in "$@"; do post_http "$idx" "$body" || return 1; done
  settle_and_diff "$idx"
}
""".strip()

# Gõ vào nút là bấm nút đó: lệch một số là gửi đi biểu mẫu còn trống. Ô nhập có nền trắng hoặc nhạt có màu, còn nút có nền xám hoặc màu đậm.
_LA_NUT_FN = r"""
mau() { convert "$D/before.png" -crop "$1" +repage -depth 8 -colorspace sRGB -format '%c' histogram:info: 2>/dev/null | sort -rn | head -1 | grep -oE '#[0-9A-Fa-f]{6}' | head -1; }
nen_nut() { python3 -c 'import sys
h=sys.argv[1]; r,g,b=(int(h[i:i+2],16) for i in (1,3,5)); lon,nho=max(r,g,b),min(r,g,b)
sys.exit(0 if (lon-nho<=6 and lon<246) or (r*299+g*587+b*114)/1000<165 else 1)' "$1"; }
khong_la_nut() {
  local m; m=$(mau "$2"); [ -n "$m" ] && nen_nut "$m" || return 0
  printf '__SCR__\t%s\tERR\t1\tCHƯA làm thao tác nào trong lần gọi này: chỗ định gõ là một nút hoặc ô bị khóa, không phải ô nhập. Xem lại số trên ảnh mới. Nếu chắc đó là ô nhập thì dùng x, y thay cho mark.\n' "$1"; return 1
}
# Nền khác hẳn dải ngay phía trên mới là nút; mục trên thanh menu thì nền liền với xung quanh.
chua_khai_nut() {
  local m n; m=$(mau "$2"); [ -n "$m" ] && nen_nut "$m" || return 0
  n=$(mau "$3"); [ "$m" != "$n" ] || return 0
  printf '__SCR__\t%s\tERR\t1\t__NUT__\n' "$1"; return 1
}
""".strip()

_MARK_SCRIPT = r"""
cc() { convert "$1" -define connected-components:verbose=true -connected-components "$2" null: | awk 'NR>1{split($2,a,/[x+]/);print a[1],a[2],a[3],a[4],($NF ~ /255/)}'; }
# Nhãn số đặt hẳn phía trên khung, và chữ số đứng một mình trong ô bảng không có khung riêng, để nhãn không che số liệu.
# Dấu vân tay thô của màn hình, để vòng lặp chính biết hai lần xem có phải cùng một cảnh không.
sig() { convert "$D/latest.png" -crop "$1" +repage -scale 10% -colorspace Gray -depth 4 gray:- 2>/dev/null | md5sum | cut -c1-12; }
probe() { printf '__SCREEN__\t0\t%s\n' "$(sig 100%x100%+0+0)"; }
links() { :; }
mark_latest() {
  local S=2 ok=0
  probe
  rm -f "$D/marked.png" "$D/m_e.png" "$D/m_l.png" "$D/m_t.png" "$D/m_b.txt" "$D/m_d.txt"
  if convert "$D/latest.png" -colorspace Gray -morphology EdgeOut Diamond:1 -threshold 6% "$D/m_e.png" 2>/dev/null &&
     convert "$D/m_e.png" \( +clone -morphology Open Rectangle:45x1 \) \( "$D/m_e.png" -morphology Open Rectangle:1x20 \) -delete 0 -compose Lighten -composite "$D/m_l.png" 2>/dev/null &&
     convert "$D/m_e.png" "$D/m_l.png" -compose MinusSrc -composite -threshold 50% -morphology Close Rectangle:9x1 "$D/m_t.png" 2>/dev/null &&
     { links; cc "$D/m_e.png" 4 | awk '!$5&&$1>=14&&$2>=12&&$1<=400&&$2<=60{print $1,$2,$3,$4}'; cc "$D/m_t.png" 8 | awk '$5&&$1>=6&&$2>=5&&$1<=500&&$2<=60&&$1*$2>=50{print $1,$2,$3,$4}'; } |
       awk -v H="$HTTP_MARKS" -v B="${BROWSER:-0}" '{cx=$3+$1/2;cy=$4+$2/2;if((H&&cy>692)||(B&&(cx>1262||cy<50||(cx>1100&&cy<86))))next;k=0;for(i=1;i<=n;i++){if(H&&!$5&&$1<12&&cx>A[i]&&cx<A[i]+W[i]&&cy>B0[i]&&cy<B0[i]+Q[i])next;if((cx-X[i])^2<($5?64:400)&&(cy-Y[i])^2<81)next;if(L[i]&&X[i]>$3&&X[i]<$3+$1&&Y[i]>$4&&Y[i]<$4+$2)k++}if(k>1)next;n++;X[n]=cx;Y[n]=cy;L[n]=$5;W[n]=$1;Q[n]=$2;A[n]=$3;B0[n]=$4;print int(cy/12),$0}' | sort -k1n -k4n | cut -d' ' -f2- > "$D/m_b.txt" &&
     awk -v S=$S -v H="$HTTP_MARKS" 'BEGIN{split(H?"red #0050d0 #007a00 #9000b0":"red red red red",C," ")}{o=C[NR%4+1];x=$3*S;y=$4*S;w=$1*S;h=$2*S;tw=length(NR)*9+3;tx=x-tw;c=y+h/2;if(H){tx=x;c=y-9}if(tx<0)tx=0;printf "fill none stroke %s stroke-width 1 rectangle %d,%d %d,%d\nstroke none fill %s rectangle %d,%d %d,%d fill white font-size 15 text %d,%d \"%d\"\n",o,x,y,x+w,y+h,o,tx,c-8,tx+tw,c+8,tx+1,c+6,NR}' "$D/m_b.txt" > "$D/m_d.txt" &&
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
    """Per-task display check status, mark map, consecutive unchanged click points, and what has been read or committed."""

    checked: bool = False
    dead_clicks: list[tuple[int, int]] = field(default_factory=list)
    marks: dict[int, tuple[int, int]] = field(default_factory=dict)
    http: bool = False
    boxes: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)
    browser: bool = True
    signature: str | None = None
    # Memory của bài màn hình: chữ các trang đã đọc (screen_doc.py) và sổ các lần bấm nút ghi nhận.
    da_doc: dict[str, str] = field(default_factory=dict)
    lan_doc: int = 0
    trang_da_doc: set[str] = field(default_factory=set)  # dấu của màn hình lúc đọc trọn trang
    dang_cuon: bool = False
    da_nhac_nut: set[tuple[int, int, str | None]] = field(default_factory=set)
    so: list[dict[str, Any]] = field(default_factory=list)

    @property
    def height(self) -> int:
        return HTTP_HEIGHT if self.http else SCREEN_HEIGHT


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _valid_coord(x: Any, y: Any) -> bool:
    return _is_int(x) and _is_int(y) and 0 <= x <= COORD_MAX and 0 <= y <= COORD_MAX


def _to_px(v: int, size: int) -> int:
    return min(size - 1, round(v * size / COORD_MAX))


def _from_px(x: int, y: int, height: int) -> str:
    """Tọa độ báo cho model, cùng thang 0..1000 với tọa độ model gửi vào."""
    return f"({round(x * COORD_MAX / SCREEN_WIDTH)},{round(y * COORD_MAX / height)})"


def _loose_actions(raw: Any) -> Any:
    """Model đôi khi gửi mảng `actions` dưới dạng chuỗi, có lúc còn viết `"x": 10, 20` thay cho `"x": 10, "y": 20`."""
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(re.sub(r'"x":\s*(\d+),\s*(\d+)', r'"x": \1, "y": \2', raw))
    except ValueError:
        return raw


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


def _http_key_combos(raw: str) -> list[list[str]]:
    combos: list[list[str]] = []
    for token in raw.split():
        t = token.lower()
        # Chuỗi kết thúc bằng `+` (như `+` hay `ctrl++`) giữ `+` cuối làm phím thay vì tạo phần rỗng.
        parts = ([p for p in t[:-1].split("+") if p] + ["+"]) if t.endswith("+") else [p for p in t.split("+") if p]
        if parts:
            combos.append([_HTTP_KEY_MAP.get(p, p) for p in parts])
    return combos


def _resolve_pos(
    idx: int,
    atype: str,
    item: dict[str, Any],
    marks: dict[int, tuple[int, int]],
    *,
    required: bool,
    height: int = SCREEN_HEIGHT,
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
                f"Error (screen): hành động {idx} ({atype}) cần x và y là số nguyên theo thang 0..{COORD_MAX}."
                if required
                else f"Error (screen): hành động {idx} ({atype}) cần cặp tọa độ hợp lệ nếu có."
            )
            return (None, None, None), msg
        return (_to_px(x, SCREEN_WIDTH), _to_px(y, height), None), None
    return (None, None, None), None


def _validate_actions(
    args: dict[str, Any], marks: dict[int, tuple[int, int]], height: int = SCREEN_HEIGHT, *, http: bool = False, browser: bool = True
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if extra := sorted(set(args) - {"actions", "commit", "read"}):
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
        if atype is None:
            # Model hay quên `type`; đoán được khi các tham số chỉ khớp một loại thao tác.
            given = {k for k, v in item.items() if v is not None}
            if given == {"keys"}:
                atype = "key"
            elif "text" in given:
                atype = "type"
            elif given in ({"mark"}, {"x", "y"}):
                atype = "click"
        if atype in ("click", "text") and isinstance(item.get("text"), str):
            atype = "type"  # bấm vào ô kèm chữ cần gõ
        if not isinstance(atype, str) or atype not in _ACTION_ALLOWED:
            return None, f"Error (screen): hành động {idx} có `type` không hợp lệ. `type` chỉ nhận: {', '.join(_ACTION_ALLOWED)}. Muốn gõ chữ vào ô số 5: {{\"type\": \"type\", \"mark\": 5, \"text\": \"chữ cần gõ\"}}."
        if bad_t := sorted({k for k, v in item.items() if v is not None} - _ACTION_ALLOWED[atype]):
            return None, f"Error (screen): hành động {idx} ({atype}) không nhận: {', '.join(bad_t)}"
        if atype in _CLICK_TYPES:
            (x, y, mark), pos_err = _resolve_pos(idx, atype, item, marks, required=True, height=height)
            if pos_err is not None:
                return None, pos_err
            if http and browser and y < 34:
                return None, "Error (screen): không bấm thanh tab, dễ đóng mất phần mềm. Đổi tab bằng phím ctrl+1, ctrl+2."
            if http and browser and x > 1262 and y > 86:
                return None, 'Error (screen): không bấm thanh cuộn. Cuộn bằng {"type": "scroll", "amount": 4}, số âm là cuộn lên.'
            parsed.append({"type": atype, "x": x, "y": y, "mark": mark})
        elif atype == "type":
            if not isinstance(text := item.get("text"), str) or not text:
                return None, f"Error (screen): hành động {idx} (type) thiếu chuỗi `text`."
            if not isinstance(clear := item.get("clear"), bool | None):
                return None, f"Error (screen): hành động {idx} (type) cần `clear` là true hoặc false."
            (x, y, mark), pos_err = _resolve_pos(idx, atype, item, marks, required=False, height=height)
            if pos_err is not None:
                return None, pos_err
            if clear is None:
                clear = x is not None
            parsed.append({"type": "type", "text": text, "clear": clear, "x": x, "y": y, "mark": mark})
        elif atype == "key":
            if not isinstance(keys := item.get("keys"), str) or not keys.strip():
                return None, f"Error (screen): hành động {idx} (key) thiếu chuỗi `keys`."
            if http:
                combos = _http_key_combos(keys)
                if any("+".join(c) in _HTTP_CLOSE_KEYS for c in combos):
                    return None, "Error (screen): không đóng tab hay cửa sổ, vì sẽ mất phiên đăng nhập. Về tab đầu bằng ctrl+1, quay lại trang trước bằng alt+left."
                parsed.append({"type": "key", "keys": " ".join("+".join(c) for c in combos), "combos": combos})
            else:
                parsed.append({"type": "key", "keys": _normalize_keys(keys)})
        elif atype == "scroll":
            amount = item.get("amount")
            if not _is_int(amount) or amount == 0:
                return None, f"Error (screen): hành động {idx} (scroll) cần `amount` nguyên khác 0."
            (x, y, mark), pos_err = _resolve_pos(idx, atype, item, marks, required=False, height=height)
            if pos_err is not None:
                return None, pos_err
            parsed.append({"type": "scroll", "amount": max(-MAX_SCROLL, min(MAX_SCROLL, amount)), "x": x, "y": y, "mark": mark})
        else:
            sec = item.get("seconds")
            if isinstance(sec, bool) or not isinstance(sec, (int, float)) or not math.isfinite(sec) or not (0 < sec <= MAX_WAIT_SEC):
                return None, f"Error (screen): hành động {idx} (wait) cần `seconds` trong (0, {MAX_WAIT_SEC}]."
            parsed.append({"type": "wait", "seconds": float(sec)})
    return parsed, None


def _format_pos(act: dict[str, Any], height: int) -> str:
    pos = _from_px(act["x"], act["y"], height)
    return f"#{act['mark']} {pos}" if act.get("mark") is not None else pos


def _action_detail(act: dict[str, Any], height: int) -> str:
    t = act["type"]
    if t in _CLICK_TYPES:
        return _format_pos(act, height)
    if t == "type":
        text = act["text"]
        return (f"{_format_pos(act, height)} " if act["x"] is not None else "") + ("(xóa chữ cũ) " if act["clear"] else "") + repr(text if len(text) <= 60 else text[:60] + "…")
    if t == "key":
        return act["keys"]
    if t == "scroll":
        return f"{act['amount']:+d}" + (f" {_format_pos(act, height)}" if act["x"] is not None else "")
    return f"{_fmt_sec(act['seconds'])}s"


def _action_cmd(idx: int, act: dict[str, Any], *, http: bool = False) -> str:
    t = act["type"]
    if t == "wait":
        return f"wait_and_diff {idx} {_fmt_sec(act['seconds'])} || return 1"
    if http:
        if t == "click":
            payloads = [{"type": "click", "x": act["x"], "y": act["y"]}]
        elif t == "right_click":
            payloads = [{"type": "click", "x": act["x"], "y": act["y"], "button": "right"}]
        elif t == "double_click":
            payloads = [{"type": "double_click", "x": act["x"], "y": act["y"]}]
        elif t == "type":
            payloads = []
            if act["x"] is not None:
                payloads.append({"type": "click", "x": act["x"], "y": act["y"]})
            if act["clear"]:
                payloads.extend([{"type": "key", "keys": ["ctrl", "a"]}, {"type": "key", "keys": ["backspace"]}])
            payloads.append({"type": "type", "text": act["text"]})
        elif t == "key":
            payloads = [{"type": "key", "keys": c} for c in act["combos"]]
        else:
            payloads = [{
                "type": "scroll",
                # Để chuột ở lề phải: đứng trên liên kết thì trình duyệt hiện địa chỉ che mất góc dưới trang.
                "x": SCREEN_WIDTH - 30 if act["x"] is None else act["x"],
                "y": HTTP_HEIGHT // 2 if act["y"] is None else act["y"],
                "dy": act["amount"],
            }]
        args = " ".join(shlex.quote(json.dumps(p, ensure_ascii=False)) for p in payloads)
        cursor = next((f"{p['x']} {p['y']}" for p in payloads if "x" in p), "")
        return f"CUR='{cursor}'; do_http {idx} {args} || return 1"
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
    btn = 5 if act["amount"] > 0 else 4
    move = f"mousemove {act['x']} {act['y']} " if act["x"] is not None else ""
    return f"do_xdo {idx} xdotool {move}click --clearmodifiers --repeat {abs(act['amount'])} {btn} || return 1"


def _build_batch_script(actions: list[dict[str, Any]], *, http: bool = False) -> str:
    grab_hdr = _HTTP_GRAB if http else _X11_GRAB
    mark_script = f"{_MARK_SCRIPT}\n{_HTTP_LINKS}" if http else _MARK_SCRIPT
    if not actions:
        return (
            f"{grab_hdr}\n"
            'rm -f "$D/before.png" "$D/prev.png" "$D/cur.png" "$D/latest.png" "$D/marked.png" "$D/err"\n'
            'if ! grab "$D/latest.png"; then tail -n 5 "$D/err" >&2; rm -f "$D/err"; exit 1; fi\n'
            'rm -f "$D/err"\n'
            f"{mark_script}\n"
            "mark_latest"
        )
    fn = _HTTP_FN if http else _XDO_FN
    steps = "\n".join(f"  {_action_cmd(i, act, http=http)}" for i, act in enumerate(actions, 1))
    kiem = "".join(f"  khong_la_nut {i} {w}x{h}+{x}+{y} || return 1\n" for i, act in enumerate(actions, 1) if http and act.get("hop") for x, y, w, h in [act["hop"]])
    kiem += "".join(
        f"  chua_khai_nut {i} {w}x{h}+{x}+{y} {w}x2+{x}+{max(0, y - 7)} || return 1\n" for i, act in enumerate(actions, 1) if http and act.get("hop_bam") for x, y, w, h in [act["hop_bam"]]
    )
    return (
        f"{grab_hdr}\n"
        f"{_SHARED_BATCH}\n"
        f"{fn}\n"
        f"{_LA_NUT_FN if kiem else ''}\n"
        f"{mark_script}\n"
        f'run_actions() {{\n  shot 0 "$D/before.png" || return 1\n{kiem}{steps}\n}}\n'
        "failed=0; run_actions || failed=1\n"
        'if [ "$failed" -eq 0 ] && [ -f "$D/before.png" ]; then mv -f "$D/before.png" "$D/latest.png"\n'
        'else grab "$D/latest.png" >/dev/null 2>&1 || mv -f "$D/before.png" "$D/latest.png" 2>/dev/null || true; fi\n'
        'if [ -s "$D/latest.png" ]; then mark_latest; fi\n'
        'rm -f "$D/before.png" "$D/prev.png" "$D/cur.png" "$D/err"'
    )


def _screen_err(http: bool, reason: str) -> str:
    if http:
        return f"Error (screen): không chụp được màn hình qua gui.local ({reason})."
    return f"Error (screen): màn hình :99 không phản hồi ({reason})."


def _parse_bbox(raw: str, height: int = SCREEN_HEIGHT) -> tuple[int, int, int, int]:
    if not (m := _BBOX_RE.match(raw.strip())):
        return 0, 0, SCREEN_WIDTH - 1, height - 1
    w, h, x, y = (int(g) for g in m.groups())
    x1, y1 = max(0, min(SCREEN_WIDTH - 1, x - 1)), max(0, min(height - 1, y - 1))
    return x1, y1, max(x1, min(SCREEN_WIDTH - 1, x1 + w - 1)), max(y1, min(height - 1, y1 + h - 1))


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
            return [], _screen_err(state.http, reason)
        if not (1 <= idx <= len(actions)):
            continue
        act = actions[idx - 1]
        detail = _action_detail(act, state.height)
        if kind == "CHANGED":
            x1, y1, x2, y2 = _parse_bbox(parts[3] if len(parts) > 3 else "", state.height)
            state.dead_clicks.clear()
            line = f"{idx}. {act['type']} {detail}: màn hình đổi ở vùng {_from_px(x1, y1, state.height)}-{_from_px(x2, y2, state.height)}"
            # Gõ trúng nhãn thì ctrl+a bôi đen cả trang: vùng đổi rộng và bắt đầu cao hơn hẳn chỗ bấm.
            if state.http and act["type"] == "type" and act["x"] is not None and x2 - x1 > 500 and y1 < act["y"] - 60:
                line += ". Vùng đổi rất rộng: xem ảnh, nếu cả trang bị bôi đen hoặc ô vẫn trống thì chữ chưa được gõ, vì bạn đã chọn khung của nhãn. Hãy chọn số của khung trống bên cạnh."
            lines.append(line)
        elif kind == "UNCHANGED":
            if act["type"] in _CLICK_TYPES:
                state.dead_clicks.append((act["x"], act["y"]))
            missed = ". Chữ chưa vào ô nào, hoặc ô đã có sẵn đúng chữ này" if state.http and act["type"] == "type" else ""
            lines.append(f"{idx}. {act['type']} {detail}: màn hình KHÔNG đổi{missed}")
        elif kind == "ERR":
            code = parts[3] if len(parts) > 3 else "1"
            stderr = parts[4].strip() if len(parts) > 4 else ""
            if stderr == "__NUT__":
                state.da_nhac_nut.add((act["x"], act["y"], state.signature))
                lines.append(CHUA_KHAI_NUT.format(detail=detail))
                continue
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


def _parse_boxes(stdout: str) -> dict[int, tuple[int, int, int, int]]:
    boxes: dict[int, tuple[int, int, int, int]] = {}
    for m in re.finditer(r"^__MARK__\t(\d+) (\d+) (\d+) (\d+) (\d+)$", stdout, re.M):
        n, x, y, w, h = (int(g) for g in m.groups())
        boxes[n] = (x, y, w, h)
    return boxes


def _input_beside(boxes: dict[int, tuple[int, int, int, int]], n: int) -> int | None:
    """Số của ô nhập nằm sát bên phải khung nhãn `n`; None nếu `n` không giống nhãn."""
    if n not in boxes or boxes[n][2] >= 130:
        return None
    x, y, w, h = boxes[n]
    # Ngay bên trái còn một khung hẹp khác: `n` là ô nhập hẹp có nhãn riêng, hoặc ô trong bảng, nên giữ nguyên.
    if any(k != n and bw < 130 and -6 <= x - (bx + bw) <= 30 and by < y + h / 2 < by + bh for k, (bx, by, bw, bh) in boxes.items()):
        return None
    found = [
        (bx, k)
        for k, (bx, by, bw, bh) in boxes.items()
        if k != n and -6 <= bx - (x + w) <= 30 and bw >= 120 and bw > 1.5 * w and by < y + h / 2 < by + bh
    ]
    return min(found)[1] if found else None


def _redirect_labels(args: dict[str, Any], state: ScreenState) -> tuple[dict[str, Any], list[str]]:
    """Model hay chọn khung nhãn khi muốn gõ: chuyển sang ô nhập bên cạnh và báo lại."""
    notes: list[str] = []
    if not isinstance(items := args.get("actions"), list):
        return args, notes
    fixed: list[Any] = []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("text"), str) and _is_int(n := item.get("mark")):
            if (target := _input_beside(state.boxes, n)) is not None:
                item = {**item, "mark": target}
                notes.append(f"Khung số {n} là nhãn nên đã gõ vào ô nhập bên phải nó, số {target}.")
        fixed.append(item)
    return {**args, "actions": fixed}, notes


def _plain(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFC", str(text)).casefold() if c.isalnum())


def _commit_error(commit: Any) -> str | None:
    """Từ chối bấm nút ghi nhận khi chính model thấy một ô đi kèm đang khác giá trị cần có."""
    if isinstance(commit, str):
        try:
            commit = json.loads(commit)
        except ValueError:
            return None
    if not isinstance(commit, dict) or not isinstance(fields := commit.get("fields"), list):
        return None
    wrong = []
    for f in fields:
        if not isinstance(f, dict) or not (needed := _plain(f.get("needed") or "")):
            continue
        shown = _plain(f.get("shown") or "")
        # Ô hẹp che bớt chữ dài: phần nhìn thấy nằm trong giá trị cần có thì coi là đúng.
        if shown != needed and not (len(shown) >= 6 and shown in needed):
            wrong.append(f"ô {f.get('name') or '?'} đang là {str(f.get('shown') or '')!r}, cần {str(f['needed'])!r}")
    if not wrong:
        return None
    return (
        f"Error (screen): CHƯA bấm gì, vì {'; '.join(wrong)}. Sửa ô đó trước (lần gọi này để `commit` là null), "
        "xem ảnh mới thấy đúng giá trị rồi mới bấm nút."
    )


def _ghi_so(commit: Any, state: ScreenState, lines: list[str]) -> None:
    """Ghi vào sổ một lần bấm nút ghi nhận, để cuối bài so với tệp kết quả."""
    if isinstance(commit, str):
        try:
            commit = json.loads(commit)
        except ValueError:
            return
    if not isinstance(commit, dict) or not str(commit.get("button") or "").strip():
        return
    fields = commit.get("fields") if isinstance(commit.get("fields"), list) else []
    state.so.append({
        "muc": str(commit.get("item") or "").strip(), "nut": str(commit["button"]).strip(),
        "o": {str(f.get("name")): str(f["needed"]) for f in fields if isinstance(f, dict) and f.get("needed")},
        "doi": any("màn hình đổi" in x for x in lines) and not any("LỖI" in x for x in lines),
    })


async def _check_health(environment: BaseEnvironment, deadline: float, http: bool = False) -> str | None:
    if (timeout := _exec_timeout(HEALTH_TIMEOUT_SEC, deadline)) is None:
        return "Error (screen): đã hết thời gian thực hiện."
    script = _HTTP_HEALTH_SCRIPT if http else _HEALTH_SCRIPT
    res = await environment.exec(f"bash -c {shlex.quote(script)}", timeout_sec=timeout)
    for line in (res.stdout or "").splitlines():
        if line.startswith("__HEALTH__\t"):
            parts = line.split("\t", 2)
            kind = parts[1] if len(parts) > 1 else ""
            if kind == "OK":
                return None
            if kind == "TOKEN":
                return "Error (screen): không đọc được /app/.gui_token."
            reason = parts[2].strip() if len(parts) > 2 and parts[2].strip() else "lỗi không xác định"
            if kind == "MOUSE":
                return f"Error (screen): công cụ chuột xdotool không hoạt động trong container ({reason})."
            return _screen_err(http, reason)
    return _screen_err(http, _last_lines(res.stderr or res.stdout or f"exit {res.return_code}"))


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


async def _read_pages(read: list[int], environment: BaseEnvironment, deadline: float, state: ScreenState, vision: dict[str, Any]) -> tuple[str | list[dict[str, Any]], bool]:
    from .screen_doc import doc

    if not state.checked:
        if health_err := await _check_health(environment, deadline, http=True):
            return health_err, False
        state.checked = True
    if not state.browser:
        return "Error (screen_read): chỉ dùng khi trình duyệt đang ở trên cùng; xem bằng `actions`.", False
    report = await doc(read, environment, deadline, state, **vision)
    # Đánh số lại màn hình hiện tại để bấm tiếp được ngay.
    out, _ = await _run_screen({"actions": []}, environment, deadline, state)
    if isinstance(out, str):
        return f"{report}\n{out}", False
    return [{"type": "text", "text": f"{report}\nẢnh dưới là màn hình hiện tại, có đánh số."}, *out[1:]], False


CHUA_KHAI_NUT = (
    "CHƯA bấm {detail} và chưa làm thao tác nào trong lần gọi này: đó là một nút mà `commit` để trống. "
    "Nút ghi nhận (duyệt, từ chối, đóng, gửi, lưu, xác nhận) thì gọi lại kèm `commit`, trong đó `rule` chép câu của đề hoặc quy chế cho phép làm đúng việc này với đúng mục này; "
    "không có câu nào cho phép, hoặc có câu cấm, thì đừng bấm. Nút chỉ để xem, lọc, mở trang thì gọi lại y như cũ."
)
NHAC_DOC = "\nCòn nhiều mục phải xem thì gọi `screen_read` một lần với ô số của tất cả các mục đó; `screen_read` với [] là đọc trọn trang này. Đừng tự mở và cuộn từng trang để đọc."


async def run_screen(
    args: dict[str, Any], environment: BaseEnvironment, deadline: float, state: ScreenState, vision: dict[str, Any] | None = None
) -> tuple[str | list[dict[str, Any]], bool]:
    """Chạy một lần gọi `screen`. Màn hình HTTP: lần xem đầu tiên thì đọc luôn trang đang mở; lần bấm hay cuộn để xem thì nhắc có `screen_read`."""
    dau_tien = not state.checked
    da_doc = ""
    acts = args.get("actions")
    chi_cuon = isinstance(acts, list) and bool(acts) and all(isinstance(a, dict) and a.get("type") == "scroll" and _is_int(a.get("amount")) and a["amount"] > 0 for a in acts)
    if chi_cuon and state.http and vision and state.browser and state.checked and not state.dang_cuon and state.signature not in state.trang_da_doc:
        # Cuộn để đọc thì đọc trọn trang luôn một lần: từng nấc cuộn là từng lượt gọi, mà ảnh cũ lại bị bỏ.
        state.trang_da_doc.add(state.signature or "")
        try:
            from .screen_doc import doc
            da_doc = await doc([], environment, deadline, state, **vision) + "\n"
            if da_doc.startswith("Error"):
                da_doc = ""
        except Exception:
            da_doc = ""
    if acts:
        state.dang_cuon = chi_cuon
    kq, co = await _run_screen(args, environment, deadline, state, vision)
    if not (state.http and vision and state.browser and isinstance(kq, list)) or isinstance(args.get("read"), list):
        return kq, co
    if dau_tien and not args.get("actions"):
        state.trang_da_doc.add(state.signature or "")
        try:
            return await _read_pages([], environment, deadline, state, vision)
        except Exception:
            return kq, co
    if args.get("actions") and not isinstance(args.get("commit"), dict):
        kq = [{"type": "text", "text": da_doc + kq[0]["text"] + NHAC_DOC}, *kq[1:]]
    return kq, co


async def _run_screen(
    args: dict[str, Any], environment: BaseEnvironment, deadline: float, state: ScreenState, vision: dict[str, Any] | None = None
) -> tuple[str | list[dict[str, Any]], bool]:
    """Validate, verify display once, run a batch of screen actions, and return annotated PNG."""
    if isinstance(args.get("actions"), str):
        args = {**args, "actions": _loose_actions(args["actions"])}
    if isinstance(args.get("read"), str):
        args = {**args, "read": _loose_actions(args["read"])}
    if isinstance(read := args.get("read"), list) and state.http and vision and all(map(_is_int, read)) and not args.get("actions"):
        return await _read_pages(read, environment, deadline, state, vision)
    args, label_notes = _redirect_labels(args, state) if state.http else (args, [])
    actions, err = _validate_actions(args, state.marks, state.height, http=state.http, browser=state.browser)
    if err is not None or actions is None:
        return err or "Error (screen): tham số không hợp lệ.", False
    if actions and (commit_err := _commit_error(args.get("commit"))) is not None:
        return commit_err, False
    refusal: str | None = None
    for act in actions:
        if act["type"] in _CLICK_TYPES:
            x, y = act["x"], act["y"]
            if sum(1 for px, py in state.dead_clicks if abs(px - x) <= DEAD_CLICK_RADIUS and abs(py - y) <= DEAD_CLICK_RADIUS) >= 2:
                refusal = f"Error (screen): đã bấm quanh {_from_px(x, y, state.height)} 2 lần mà màn hình không đổi. Chọn vị trí khác hẳn hoặc dùng bàn phím."
                break
    if not state.checked:
        if health_err := await _check_health(environment, deadline, http=state.http):
            return health_err, False
        state.checked = True
    if (timeout := _exec_timeout(BATCH_TIMEOUT_SEC, deadline)) is None:
        return "Error (screen): đã hết thời gian thực hiện.", False
    exec_actions = [] if refusal is not None else actions
    khai = isinstance(args.get("commit"), dict) or (isinstance(args.get("commit"), str) and args["commit"].lstrip().startswith("{"))
    for act in exec_actions if state.http and state.browser else []:
        if act["type"] == "click" and not khai and (act["x"], act["y"], state.signature) not in state.da_nhac_nut:
            act["hop_bam"] = next((b for n, b in state.boxes.items() if state.marks.get(n) == (act["x"], act["y"])), None)
        if act["type"] == "type" and act["x"] is not None:
            act["hop"] = next((b for n, b in state.boxes.items() if state.marks.get(n) == (act["x"], act["y"])), None)
    res = await environment.exec(f"bash -c {shlex.quote(_build_batch_script(exec_actions, http=state.http))}", timeout_sec=timeout)
    if not exec_actions:
        if res.return_code != 0:
            return refusal or _screen_err(state.http, _last_lines(res.stderr or res.stdout or f"exit {res.return_code}")), False
        lines: list[str] = []
    else:
        lines, init_err = _parse_batch_output(res.stdout or "", exec_actions, state)
        if init_err is not None:
            return init_err, False
        if not lines:
            return _screen_err(state.http, _last_lines(res.stderr or res.stdout or f"exit {res.return_code}")), False
        _ghi_so(args.get("commit"), state, lines)
    parsed_marks, mark_failed = _parse_marks(res.stdout or "")
    seen = re.search(r"^__SCREEN__\t([01])\t(\w+)$", res.stdout or "", re.M)
    state.signature = seen[2] if seen else None
    if seen:
        state.browser = seen[1] == "1"
    data, used_marked, img_err = await _fetch_screen_image(environment, deadline, state, parsed_marks, mark_failed)
    state.boxes = _parse_boxes(res.stdout or "") if used_marked else {}
    if img_err is not None or data is None:
        return refusal or img_err or "Error (screen): không đọc được ảnh PNG màn hình.", False
    if refusal is not None:
        report = refusal
    else:
        if not exec_actions:
            report = "Ảnh chụp màn hình, phóng to 2 lần, có đánh số từng ô." if used_marked else "Ảnh chụp màn hình."
        else:
            report = "\n".join([*lines, *label_notes])
        if (n_dead := len(state.dead_clicks)) >= 3:
            report += f"\nĐã {n_dead} lần bấm không có tác dụng. Nhìn lại ảnh mới, chọn ô số khác, hoặc dùng bàn phím (Tab, Enter, mũi tên, ctrl+Tab)."
    b64 = base64.b64encode(data).decode("ascii")
    return [{"type": "text", "text": report}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}], False
