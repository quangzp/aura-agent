"""Đọc nhiều màn hình trong một lần gọi: code tự cuộn, tự mở từng mục và chụp, rồi model đọc ảnh chép chữ cả loạt một lượt.

Chữ đọc được ở lại trong lời hệ thống tới cuối bài, nên không phải mở lại trang chỉ vì ảnh cũ đã bị bỏ. Chỉ dùng cho màn hình qua HTTP
có trình duyệt ở trên cùng: ở đó cuộn trang và quay lại trang trước luôn làm được theo cùng một cách.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import shlex
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .screen import _HTTP_FN, _HTTP_GRAB, _SHARED_BATCH, ScreenState
from .tools import _exec_timeout

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from .llm import ModelPool
    from .trajectory import TrajectoryLogger

MAX_MO = 12
MAX_CUON = 7  # số màn hình của một trang
ANH_MOT_LUOT = 4  # nhiều hơn thì model đọc ảnh hay chép thiếu dòng
MAX_ANH = 32
NAC = 4  # một nấc cuộn khoảng 120 điểm ảnh; phần nhìn thấy của trang cao khoảng 550, nên 4 nấc vẫn còn gối lên nhau
GIAY_DOC = 110
TRAN_CHU = 24_000  # tổng chữ giữ trong lời hệ thống
NOI = "/tmp/.doc_man_hinh"

# Vùng nội dung của trình duyệt, bỏ thanh tab và thanh địa chỉ. So hai ảnh theo số điểm khác nhau vì con trỏ và dòng đang rê có thể đổi màu.
_SCRIPT = r"""
N=__NOI__; rm -rf "$N"; mkdir -p "$N"
VUNG=1262x578+0+86  # bỏ mép dưới, chỗ trình duyệt hiện địa chỉ của liên kết đang rê
gui() { post_http 1 "$1" >/dev/null; }
phim() { gui "{\"type\":\"key\",\"keys\":$1}"; }
khac() { compare -metric AE -fuzz 8% -extract "$3" "$1" "$2" null: 2>&1 | awk '{printf "%.0f",$1}'; }
giong() { local k; k=$(khac "$1" "$2" "$VUNG"); [ "${k:-999999}" -lt "$3" ]; }
cung_dia_chi() { local k; k=$(khac "$1" "$2" 1000x26+130+50); [ "${k:-999999}" -lt 25 ]; }
yen() { local i=0; sleep 0.35; grab "$1" || return 1
  while [ $i -lt 10 ]; do sleep 0.25; grab "$N/t.png" || return 1; if compare -metric AE "$1" "$N/t.png" null: >/dev/null 2>&1; then rm -f "$N/t.png"; return 0; fi; mv -f "$N/t.png" "$1"; i=$((i+1)); done; }
ne() { gui '{"type":"scroll","x":1262,"y":400,"dy":-1}'; }  # đưa con trỏ ra mép, kẻo nó che mất chữ số
het_gio() { [ $SECONDS -ge __GIAY__ ]; }
# chụp trang đang mở từ đầu tới cuối; cuộn mà màn hình không đổi là đã hết trang
doc_trang() { local k=1; phim '["ctrl","home"]'; ne; yen "$N/$1_1.png" || return 1
  while [ $k -lt __CUON__ ] && ! het_gio; do
    gui '{"type":"scroll","x":1262,"y":400,"dy":__NAC__}'; yen "$N/tiep.png" || return 1
    giong "$N/$1_$k.png" "$N/tiep.png" 300 && { rm -f "$N/tiep.png"; echo "__TRANG__ $1 $k het"; return 0; }
    k=$((k+1)); mv "$N/tiep.png" "$N/$1_$k.png"
  done; echo "__TRANG__ $1 $k con"; }
# về lại trang có danh sách
ve() { local d; yen "$N/ve.png"
  for d in '["alt","left"]' '["ctrl","1"]' '["alt","left"]'; do cung_dia_chi "$N/goc.png" "$N/ve.png" && return 0; phim "$d"; yen "$N/ve.png" || return 1; done
  cung_dia_chi "$N/goc.png" "$N/ve.png"; }
# Mở ở tab bên cạnh thì danh sách đứng yên: bộ lọc và chỗ đang cuộn còn nguyên. Không phải liên kết thì không có tab mới, khi đó mới bấm thường.
# Đang có sẵn tab khác thì không biết tab mới nằm ở đâu, chữ sẽ gán nhầm mục: cũng bấm thường.
mot_tab() { local d; d=$(convert "$N/nay.png" -crop 780x26+340+4 +repage -format '%k' info: 2>/dev/null); [ "${d:-99}" -le 2 ]; }
tab_moi() { local k; mot_tab || return 1; gui "{\"type\":\"click\",\"x\":$1,\"y\":$2,\"button\":\"middle\"}"; yen "$N/tab.png" || return 1
  k=$(khac "$N/nay.png" "$N/tab.png" 1100x34+0+0); [ "${k:-0}" -gt 200 ] || return 1
  phim '["ctrl","pagedown"]'; yen "$N/mo.png"; ! cung_dia_chi "$N/goc.png" "$N/mo.png"; }
# chỗ sắp bấm phải còn đúng chữ như ảnh model đã nhìn: danh sách tải lại có thể xê dịch
con_cho() { local k t x=$(($1-70)) y=$(($2-11)); [ $x -lt 0 ] && x=0
  for t in 1 2 3; do grab "$N/nay.png" || return 1; k=$(khac "$N/goc.png" "$N/nay.png" 140x22+$x+$y); [ "${k:-9999}" -lt 60 ] && return 0; sleep 0.7; done; return 1; }
"""


def _script(diem: list[tuple[int, int]], giay: int, nac: int = NAC) -> str:
    than = _SCRIPT.replace("__NOI__", NOI).replace("__GIAY__", str(giay)).replace("__CUON__", str(MAX_CUON)).replace("__NAC__", str(nac))
    if not diem:
        than += "\ndoc_trang 0; phim '[\"ctrl\",\"home\"]'\n"
    else:
        than += '\nyen "$N/goc.png"\n'
        for i, (x, y) in enumerate(diem, 1):
            than += (
                f"het_gio && exit 0; if ! con_cho {x} {y}; then echo '__XE_DICH__ {i}'; else\n"
                f"if tab_moi {x} {y}; then doc_trang {i}; phim '[\"ctrl\",\"w\"]'; else\n"
                f"grab \"$N/truoc.png\"; gui '{json.dumps({'type': 'click', 'x': x, 'y': y})}'; yen \"$N/mo.png\"\n"
                f"if giong \"$N/truoc.png\" \"$N/mo.png\" 9000; then echo '__KHONG_MO__ {i}'; dung_yen=1; else doc_trang {i}; dung_yen=; fi; fi\n"
                f"[ -n \"$dung_yen\" ] || ve || {{ echo '__KHONG_VE__ {i}'; exit 0; }}; dung_yen=; fi\n"
            )
    return f"{_HTTP_GRAB}\n{_SHARED_BATCH}\n{_HTTP_FN}\n{than}"


def gop_chu(doan: list[str]) -> str:
    """Nối các màn hình liên tiếp của một trang; dòng đủ dài đã có ở màn hình ngay trước là phần cuộn gối nhau hoặc thanh đứng yên."""
    ra: list[str] = []
    truoc: set[str] = set()
    for d in doan:
        dong = [" ".join(x.split()) for x in d.splitlines() if x.strip()]
        ra += [x for x in dong if len(x) < 12 or x not in truoc]
        truoc = set(dong)
    return "\n".join(ra)


def phan_memory(state: ScreenState) -> str:
    """Phần lời hệ thống chứa mọi trang đã đọc; quá dài thì bỏ trang cũ nhất và nói rõ."""
    if not state.da_doc:
        return ""
    ra, con, bo = [], TRAN_CHU, []
    for ten, chu in reversed(state.da_doc.items()):
        if len(chu) > con:
            bo.append(ten)
            continue
        con -= len(chu)
        ra.append(f"### {ten}\n{chu}")
    return (
        "\n\n## Đã đọc từ màn hình\nMáy chép chữ từ ảnh, đúng tại lúc đọc; mã hay số nào thấy lạ thì mở lại đúng chỗ đó để nhìn. Không cần mở lại trang đã có ở đây.\n\n"
        + "\n\n".join(reversed(ra)) + (f"\n\n(Đã bỏ vì quá dài: {', '.join(bo)})" if bo else "")
    )


MA = re.compile(r"\b[A-Za-z]{1,8}-[\w-]*\d[\w-]*\b")


def _dau_trang(chu: str) -> tuple[list[str], list[str]]:
    dong = chu.splitlines()
    return dong[:3], MA.findall("\n".join(dong[:12]))


async def so_voi_ket_qua(state: ScreenState, environment: BaseEnvironment, de: str, deadline: float) -> tuple[str, bool]:
    """So sổ các lần bấm nút ghi nhận với mã có trong tệp kết quả. Trả về (lời kể cho model, có mục chưa thấy bấm không)."""
    from .verify import _OUTPUT_PATH_RE

    try:
        ds = " ".join(shlex.quote(p) for p in dict.fromkeys(_OUTPUT_PATH_RE.findall(de)) if p.lower().endswith((".json", ".csv", ".txt", ".md")))
        chu = ((await environment.exec(f"bash -c {shlex.quote(f'head -c 40000 {ds}')}", timeout_sec=_exec_timeout(10, deadline) or 1)).stdout or "") if ds else ""
    except Exception:
        chu = ""
    dong = [f"- {x['muc'] or '(không ghi mã)'}: {x['nut']}" + (f" ({', '.join(f'{k}: {v}' for k, v in x['o'].items())})" if x["o"] else "") + ("" if x["doi"] else ", màn hình KHÔNG đổi") for x in state.so]
    da = " ".join(x["muc"] for x in state.so if x["doi"]).upper()
    trong_tep = list(dict.fromkeys(MA.findall(chu)))
    thieu = [m for m in trong_tep if m.upper() not in da]
    if not dong:
        return "\n\nSổ thao tác: chưa lần nào bấm nút ghi nhận." + (" Đề bắt duyệt, từ chối, sửa, gửi gì thì việc đó CHƯA làm." if chu else ""), False
    ra = "\n\nSổ thao tác (theo `commit`):\n" + "\n".join(dong)
    if thieu:
        ra += f"\nCó trong tệp kết quả mà chưa thấy bấm nút ghi nhận: {', '.join(thieu[:20])}."
    if la := [x["muc"] for x in state.so if x["doi"] and x["muc"] and trong_tep and not any(m.upper() in x["muc"].upper() for m in trong_tep)]:
        ra += f"\nĐã bấm nhưng không có trong tệp kết quả: {', '.join(dict.fromkeys(la))}."
    return ra, bool(thieu)


async def _lay_anh(environment: BaseEnvironment, ten: list[str], deadline: float) -> dict[str, str]:
    """Cắt phần nội dung rồi tải về. Phóng to không làm đọc đúng hơn mà tốn gấp mấy lần token."""
    lenh = f"cd {NOI} && for f in {' '.join(ten)}; do convert $f.png -crop 1262x606+0+86 +repage -quality 92 $f.jpg; done; tar cf anh.tar {' '.join(f'{t}.jpg' for t in ten)}"
    await environment.exec(f"bash -c {shlex.quote(lenh)}", timeout_sec=_exec_timeout(40, deadline) or 1)
    with tempfile.TemporaryDirectory(prefix="vnpt_doc_") as tmp:
        import tarfile
        dich = Path(tmp) / "anh.tar"
        await asyncio.wait_for(environment.download_file(f"{NOI}/anh.tar", dich), max(1.0, deadline - time.monotonic()))
        with tarfile.open(dich) as t:
            return {m.name[:-4]: base64.b64encode(t.extractfile(m).read()).decode("ascii") for m in t.getmembers() if m.isfile() and m.name.endswith(".jpg")}


async def doc(
    marks: list[int], environment: BaseEnvironment, deadline: float, state: ScreenState, *, client: AsyncOpenAI, model: str, pool: ModelPool, trajectory: TrajectoryLogger,
) -> str:
    """Đọc trang đang mở (`marks` rỗng) hoặc mở lần lượt từng ô số rồi đọc. Trả về báo cáo ngắn; chữ nằm trong `state.da_doc`."""
    from .documents import _transcribe_items

    if la := [m for m in marks if m not in state.marks]:
        return f"Error (screen): không có ô số {', '.join(map(str, la))} trên ảnh mới nhất. Nhìn lại ảnh rồi chọn số khác."
    bo, marks = marks[MAX_MO:], marks[:MAX_MO]
    giay = min(GIAY_DOC, int(deadline - time.monotonic()) - 60)
    if giay < 15:
        return "Error (screen): không còn đủ giờ để đọc cả loạt; xem bằng `actions`."
    res = await environment.exec(f"bash -c {shlex.quote(_script([state.marks[m] for m in marks], giay))}", timeout_sec=giay + 30)
    ra = res.stdout or ""
    trang = [(int(m[1]), int(m[2]), m[3]) for m in re.finditer(r"^__TRANG__ (\d+) (\d+) (\w+)$", ra, re.M)]
    if not trang:
        return "Error (screen): chưa đọc được trang nào" + (", bấm các số đó không mở ra trang mới." if "__KHONG_MO__" in ra else f" ({(res.stderr or ra)[-200:].strip()}).")
    anh = [f"{i}_{k}" for i, n, _ in trang for k in range(1, n + 1)][:MAX_ANH]
    du_lieu = await _lay_anh(environment, anh, deadline)
    lo = [[(t, 0, du_lieu[t]) for t in anh[a:a + ANH_MOT_LUOT] if t in du_lieu] for a in range(0, len(anh), ANH_MOT_LUOT)]
    chep: dict[Any, str] = {}
    for kq in await asyncio.gather(*(_transcribe_items(client, model, trajectory, deadline, x, pool) for x in lo)):
        chep.update(kq)
    dong = []
    for i, n, het in trang:
        doan = [chep.get((f"{i}_{k}", 0), "") for k in range(1, n + 1)]
        chu = gop_chu([d for d in doan if d])
        if not chu:
            dong.append(f"- {f'ô số {marks[i - 1]}' if marks else 'trang này'}: chụp được nhưng CHƯA chép được chữ, xem lại bằng `actions`")
            continue
        ung = [x.strip("#*| ") for x in chu.splitlines() if len(x.strip("#*| ")) > 3 and x.count("|") < 3 and x[:1] not in "←<"]
        dau = next((x for x in ung[:4] if MA.search(x)), ung[0] if ung else "trang")[:60]  # dòng đầu thường chỉ là tên phần mềm
        thieu = [str(k) for k in range(1, n + 1) if (f"{i}_{k}", 0) not in chep]  # đọc ra rỗng là trang trắng, không phải thiếu
        state.lan_doc += 1
        ten = f"[Đ{state.lan_doc}] {dau}"
        # Đọc lại đúng trang cũ thì bản mới thay bản cũ, để không còn trạng thái đã lỗi thời.
        for cu in [t for t, c in state.da_doc.items() if t.split("] ", 1)[1] == dau and _dau_trang(c) == _dau_trang(chu)]:
            del state.da_doc[cu]
        ghi = [f"thiếu chữ màn hình thứ {', '.join(thieu)}"] * bool(thieu) + ["trang còn dài hơn, cuộn tiếp để xem phần cuối"] * (het != "het")
        state.da_doc[ten] = chu + (f"\n({'; '.join(ghi)})" if ghi else "")
        dong.append(f"- {f'ô số {marks[i - 1]}' if marks else 'trang này'}: {ten}, {n} màn hình" + (f" ({'; '.join(ghi)})" if ghi else ""))
    dong += [f"- ô số {marks[int(i) - 1]}: bấm mà không mở ra trang nào" for i in re.findall(r"^__KHONG_MO__ (\d+)$", ra, re.M)]
    dong += [f"- ô số {marks[int(i) - 1]}: danh sách đã xê dịch sau khi quay lại nên chưa bấm; xem số mới trên ảnh rồi đọc tiếp" for i in re.findall(r"^__XE_DICH__ (\d+)$", ra, re.M)]
    if m := re.search(r"^__KHONG_VE__ (\d+)$", ra, re.M):
        dong.append(f"- Đọc xong ô số {marks[int(m[1]) - 1]} thì không quay về đúng danh sách được nên dừng ở đó; nhìn ảnh rồi tự quay về.")
    da = {i for i, *_ in trang} | {int(i) for i in re.findall(r"^__(?:KHONG_MO|XE_DICH)__ (\d+)$", ra, re.M)}
    if con := [str(m) for i, m in enumerate(marks, 1) if i not in da] + [str(m) for m in bo]:
        dong.append(f"- Chưa mở: ô số {', '.join(con)}")
    return "Đã đọc, nội dung nằm ở mục \"Đã đọc từ màn hình\" trong lời hệ thống:\n" + "\n".join(dong)
