# Goal
`harness/screen.py` lets an LLM drive a desktop app on an X display (1280x800). Real runs showed the model cannot name pixel coordinates (0/10 hits), but reliably picks a numbered box. Every screenshot returned by the `screen` tool must therefore carry numbered boxes, and clicks must accept that number. Two behaviours seen in real runs must also be fixed: endless repeats of a refused click, and finishing without having done the work.

# Scope
- May change: `harness/screen.py`, `harness/loop.py`, `harness/prompts.py`, `tests/test_screen.py`
- Read-only reference: the rest of `harness/`
- Don't touch: anything else

# Size
About 100 changed lines in `screen.py`, under 20 in the other harness files, about 60 in tests. No settings, no second model, no OCR, no new dependencies.

# Requirements and constraints
1. Annotated screenshot. After each run (also for `actions: []`), a bash step in the container turns `/tmp/.screen/latest.png` into `/tmp/.screen/marked.png` at 2x with numbered boxes, using the tested script below with paths adapted to `/tmp/.screen/` (use separate temp file names, delete them afterwards, keep `latest.png` and `marked.png`). It prints one line per box, `n x y w h` in screen pixels; prefix them with `__MARK__\t` so they parse apart from `__SCR__` lines. Run it in the same `environment.exec` as the actions. Do not change the image-processing parameters. The PNG sent to the model is `marked.png`; if marking failed or it exceeds the size limit, send `latest.png` and clear the marks. The script takes about 2.6 s; raise the batch timeout by 15 s.
2. `ScreenState.marks: dict[int, tuple[int, int]]`: number -> centre (`x + w // 2`, `y + h // 2`), replaced after every returned image.
3. `click`, `double_click`, `right_click`, `scroll` accept integer `mark` instead of `x`,`y`. Clicks need exactly one of the two forms; scroll at most one. Resolve the mark to x,y during validation, before anything runs; an unknown mark runs nothing and returns the error below. Everything after that (dead-click rule, commands, report lines) works on x,y as today; report lines for a mark show `#12 (842,532)`.
4. A refused click (dead-click rule) must return the refusal text together with a fresh annotated screenshot, not text only. Run no action.
5. `key`: map these names case-insensitively to X keysyms per `+`-separated part: up, down, left, right, tab, enter/return -> Return, esc/escape -> Escape, space, backspace -> BackSpace, delete, home, end, pageup -> Prior, pagedown -> Next. Leave other parts unchanged.
6. Finish check in `loop.py`: with `screen_state` set, the first `finish` call that would succeed is held back once (same time and step conditions as the existing verify block, but not counted in `verify_blocks`) with the text below. A later `finish` goes through as today. Store the flag in `ScreenState` (`finish_checked: bool = False`).
7. Tool description and parameter descriptions: say that `mark` is the white number on red just left of the box in the latest image, that it is preferred, and x,y (1280x800 screen pixels) only for spots without a number.
8. Behaviour without a screen stays unchanged byte for byte.

Tested marking script (args: input, output, scale; scale is always 2):
```bash
# args: img out scale
cd /tmp; S=$3
cc() { convert $1 -define connected-components:verbose=true -connected-components $2 null: | awk 'NR>1{split($2,a,/[x+]/);print a[1],a[2],a[3],a[4],($NF ~ /255/)}'; }
convert $1 -colorspace Gray -morphology EdgeOut Diamond:1 -threshold 6% e.png
convert e.png \( +clone -morphology Open Rectangle:45x1 \) \( e.png -morphology Open Rectangle:1x20 \) -delete 0 -compose Lighten -composite l.png
convert e.png l.png -compose MinusSrc -composite -threshold 50% -morphology Close Rectangle:9x1 t.png
{ cc e.png 4 | awk '!$5&&$1>=14&&$2>=12&&$1<=400&&$2<=60{print $1,$2,$3,$4}'; cc t.png 8 | awk '$5&&$1>=6&&$2>=5&&$1<=500&&$2<=60&&$1*$2>=50{print $1,$2,$3,$4}'; } |
 awk '{cx=$3+$1/2;cy=$4+$2/2;for(i=1;i<=n;i++)if((cx-X[i])^2<400&&(cy-Y[i])^2<81)next;n++;X[n]=cx;Y[n]=cy;print int(cy/12),$0}' | sort -k1n -k4n | cut -d' ' -f2- > b.txt
awk '{print NR,$3,$4,$1,$2}' b.txt
awk -v S=$S '{x=$3*S;y=$4*S;w=$1*S;h=$2*S;tw=length(NR)*9+3;tx=x-tw;if(tx<0)tx=0;printf "fill none stroke red stroke-width 1 rectangle %d,%d %d,%d\nstroke none fill red rectangle %d,%d %d,%d fill white font-size 15 text %d,%d \"%d\"\n",x,y,x+w,y+h,tx,y+h/2-8,tx+tw,y+h/2+8,tx+1,y+h/2+6,NR}' b.txt > d.txt
convert $1 -resize ${S}00% -draw "$(cat d.txt)" $2
```

# Allowed adaptations
- Bash quoting and structure of the script, as long as the ImageMagick operations and the awk filters stay equivalent.

# Names and text
- Unknown mark: `Error (screen): không có ô số {mark} trên ảnh mới nhất. Nhìn lại ảnh rồi chọn số khác.`
- Both or neither form: `Error (screen): hành động {idx} ({atype}) cần `mark` hoặc cặp x, y (chỉ một trong hai).`
- Screenshot-only line: `Ảnh chụp màn hình, phóng to 2 lần, có đánh số từng ô.`
- Finish hold-back: `Chưa kết thúc: hãy gọi `screen` với `actions` rỗng, xem lại từng màn hình liên quan và đối chiếu với đề: từng mục phải xử lý đã đổi trạng thái đúng chưa, có mục nào chưa làm không. Việc nào chưa làm được thì làm tiếp. Chỉ gọi `finish` khi đã nhìn thấy kết quả trên màn hình.`
- `SCREEN_PROMPT` = "\n\n## Phần mềm trên màn hình\nDùng công cụ `screen` để thao tác, không gọi `xdotool` hay `import` qua `shell`. Lần đầu gọi `screen` với `actions` rỗng để xem màn hình. Trong ảnh, mỗi ô chữ, nút, ô nhập có khung đỏ và một số trắng trên nền đỏ ở ngay bên trái khung: bấm bằng cách đưa số đó vào `mark`, đừng tự đoán tọa độ. Số thay đổi sau mỗi ảnh, luôn dùng số trên ảnh mới nhất. Muốn chọn một dòng trong bảng thì bấm một ô bất kỳ của đúng dòng đó. Nếu số che mất chữ, xem ảnh gốc `/tmp/.screen/latest.png` bằng `view_image`. Chỉ gộp nhiều thao tác khi chúng không làm đổi vị trí các ô. Đọc dòng báo màn hình có đổi hay không trước khi làm tiếp. Thao tác không sửa lại được (duyệt, từ chối, lưu): kiểm tra đúng dòng đang chọn trên ảnh rồi mới bấm, bấm xong nhìn lại trạng thái của dòng đó. Không ghi kết quả đoán và không báo xong khi chưa thao tác được."

# Don't
- Don't mention or special-case any task, app name, button or coordinate.
- Don't weaken existing assertions; update them only where the described behaviour changed.

# Done when
- Agent checks: consistent imports and names; if a shell is available, `../venv/Scripts/python.exe -B tests/test_screen.py` from this directory. New tests: mark resolves to the right centre; unknown mark and both/neither form run nothing; marks replaced after a new image; fallback to `latest.png` clears marks; refusal returns an image; key mapping; finish held back exactly once.
- Final check: Claude runs all tests and real containers.

# Report
Anything unverified, especially quoting of the embedded script.
