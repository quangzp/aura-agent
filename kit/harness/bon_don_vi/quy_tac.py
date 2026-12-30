"""Bài có nhiều quy định mà dữ liệu đã tải đủ: `v-pro` viết quy tắc thành hàm trong một request, code áp lên mọi mục rồi kiểm.

Hai kiểu. Cộng, đếm số liệu theo kỳ thì GHI SỔ: mỗi mục tự ghi vào sổ phần nó đóng góp. Phải quyết định, chọn, đối chiếu thì lập
BẢNG XÉT: mỗi đối tượng một dòng, mỗi điều kiện một cột, quyết từ bảng. Cả hai: phần thấy dữ liệu không được chọn sẵn theo kết quả, và
nguồn nào không dùng tới thì phải nói lý do. Hỏng thì trả None, bước được làm theo cách thường với dữ liệu đã tải sẵn.
"""
from __future__ import annotations

import ast
import asyncio
import json
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import openai

from .. import verify
from . import huong_dan, lap_tinh
from .thu_nguon import BANG_XET, DU_LIEU, chay

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory
    from .plan import Buoc, Plan

SCRIPT = "/tmp/quy_tac.py"
# Còn ít giờ hơn thế này thì không kịp viết và chạy.
GIAY_TOI_THIEU = 60.0
# `v-pro` hết hạn mức thì chờ chừng này rồi mới nhờ model khác; model nhỏ viết sổ sai nhiều hơn hẳn.
CHO_MODEL = 75.0
NHIP_CHO = 6.0
# Chờ cả model cuối cùng quá chừng này thì thôi, để cách làm thường (dùng được model khác) còn giờ.
CHO_TOI_DA = 120.0
LAN_VIET = 3
XEM = "XEM LẠI: "
HAM = {"so": ("ghi_so", "tra_so"), "xet": ("lap_bang", "quyet"), "tep": ()}
CHAY = {"so": "ap_quy_tac", "xet": "ap_bang_xet", "tep": "chay_script"}
# Chữ của các bảng dài hơn thế này thì không đưa trọn vào một lời nhắc được.
TRAN_BANG = 30000
_HERE = Path(__file__).resolve().parent
MAX_TOKENS = 8192

LOI_NHAC = """Viết một module Python định nghĩa quy tắc tính. Code khác đã tải đủ dữ liệu, sẽ gọi hai hàm của bạn trên TOÀN BỘ dữ liệu, kiểm sổ rồi ghi tệp kết quả. Đúng khung này:

```python
KHONG_DUNG = {{}}  # {{"tên tập": "lý do"}}. Các tập: {tap}. Tập nào không dùng tới (ví dụ số tổng hợp sẵn tính khác quy định) thì PHẢI khai ở đây

def ghi_so(dl):
    so = []
    # với MỖI tập: các vế quy định (mã) quyết định mục nào được ghi, thuộc kỳ nào, góp bao nhiêu
    # for x in dl["tên tập"]: so.append({{"tap": "tên tập", "goc": mã mục, "ky": ..., ...}})
    return so

def tra_so(so):
    ...
    return {{{tep}}}
```

`ghi_so(dl)`: `dl` là dict {{tên tập: list dict}} đúng như phần Dữ liệu. Trả về một list dict phẳng.
- Với mỗi tập, một vòng lặp đi qua TẤT CẢ mục của tập, mỗi mục tự ghi vào sổ phần nó đóng góp, kèm các cột để lọc và nhóm về sau, số lượng, số tiền (trừ thì ghi âm). Mỗi chứng từ có ngày riêng là một dòng riêng, không gộp vào chứng từ cha. Tập chỉ để tra cứu thông tin theo mã thì không cần dòng sổ.
- Kết quả đếm chứng từ thì đếm dòng có `tap` là tập của chính loại chứng từ đó, không suy từ dòng hàng hay phiếu đi kèm; vậy tập ấy cũng phải có dòng sổ.
- `ky` là kỳ của chính mục đó, xét đủ mọi nhánh "nếu ... thì", kể cả mục bị chuyển sang kỳ khác.
- Hàm này CHƯA biết đề hỏi gì: không nhắc tháng, đơn vị hay ngưỡng nào trong đề, không bỏ mục chỉ vì đề không cần nó. Thứ chỉ loại ở một loại kết quả thì ghi thành cột để lọc sau. Mọi dòng có cùng bộ cột, bắt buộc có `tap`.

`tra_so(so)`: chỉ được dùng `so`. Mỗi kết quả chỉ lọc `so` theo cột rồi cộng, đếm hoặc xếp. Ghi chú mã vế áp cho riêng kết quả đó; quy định của loại kết quả này không áp cho loại khác. In số dòng sổ đã dùng cho từng kết quả. Trả về nội dung từng tệp kết quả: đối tượng JSON với tệp .json, list dict với .csv và .xlsx.

Chỉ dùng thư viện chuẩn, thêm được `from co_ban import lam_tron` (lam_tron(x, don_vi, kieu="gan" | "len" | "xuong") ra int: gần nhất, nửa thì lên | làm tròn lên | làm tròn xuống; chọn đúng kiểu quy định viết, chỉ được bỏ kieu khi làm tròn gần nhất tới 1 đồng). Cột có ghi "mục trống" thì phải xử lý chỗ trống. Ghi chú trong code ngắn, không viết lời suy nghĩ. Chỉ trả về một khối ```python.

## Đề bài
{de}

## Quy định
{quy_dinh}

## Dữ liệu
{du_lieu}"""

LOI_NHAC_XET = """Viết một module Python quyết định công việc dưới đây theo đúng quy định. Code khác đã tải đủ dữ liệu, sẽ gọi hai hàm của bạn, kiểm rồi ghi kết quả. Đúng khung này:

```python
KHONG_DUNG = {{}}  # {{"tên nguồn": "lý do"}} cho mỗi tập, mỗi chứng từ không ảnh hưởng tới kết quả
DOC = {{}}  # điều phải đọc hiểu lời văn hoặc chứng từ mới biết, ghi kèm tên chứng từ hoặc mã mục đã đọc

def lap_bang(dl):
    bang = []
    # mỗi đối tượng phải xét là MỘT dòng: mã, các dữ kiện, rồi mỗi điều kiện của quy định một cột
    return bang

def quyet(bang):
    ...
    return {{{tep}}}
```

Trước hết xác định ĐỐI TƯỢNG: thứ nhỏ nhất mà quy định xét riêng (từng món trong yêu cầu, từng phiếu, từng cặp người với khung giờ), không phải cả yêu cầu nếu quy định xét từng phần.

`lap_bang(dl)`: `dl` là dict {{tên tập: list dict}} đúng như phần Dữ liệu.
- Tạo dòng cho MỌI đối tượng ứng viên, kể cả đối tượng sẽ bị loại; không lọc bớt trước khi xét.
- Mỗi vế quy định thành một cột, ghi chú mã vế (#Q03) ngay cạnh. Cột ghi giá trị thật dùng để xét (ngày, số tiền, trạng thái, số ngày đã qua) rồi mới tới đúng/sai. Xét đủ mọi vế cho mọi dòng, đừng dừng ở vế đầu tiên bị vướng.
- Một điều kiện dựa vào nhiều nguồn (bảng, thư, tệp kèm, thông báo) thì gộp đủ các nguồn đó. Dòng bị hủy, hết hiệu lực, gửi từ người không đúng thì bỏ theo quy định. Một sự việc ghi ở hai nguồn (cùng mã đơn, cùng phiếu) chỉ được đếm, cộng một lần.
- Giá trị nào có trong `dl` thì tra từ `dl` theo mã, không chép tay. Thứ nằm trong lời văn (thân thư, nội dung yêu cầu, ghi chú) hoặc chứng từ thì BẠN đọc hiểu rồi ghi sẵn vào DOC, đủ mọi mục phải xét; đừng viết code hay regex tách chữ, vì câu chữ mỗi nơi một kiểu. Tiền, ngày, đếm đều do code tính.

`quyet(bang)`: chỉ thấy `bang` và DOC, không thấy `dl` hay biến của `lap_bang`; nên bảng phải có sẵn mọi cột cần để ghi kết quả (tên, địa chỉ nhận, mã thư được trả lời...). Áp thứ tự ưu tiên, giới hạn chung giữa các dòng, cách chọn khi có nhiều phương án (thử đủ mọi phương án bằng code), mã lý do. Trả về nội dung từng tệp: JSON với tệp .json, list dict với .csv và .xlsx.
{viec_sau}
Chỉ dùng thư viện chuẩn, thêm được `from co_ban import doi_ngay, doi_thang, doi_tien, lam_tron` (doi_thang("T3/2026") ra "2026-03", so trước sau được; doi_ngay("05/03/2026") ra date, hiểu cả 2026-03-05; doi_tien("1.250.000 đ") ra int; lam_tron(x, don_vi, kieu="gan" | "len" | "xuong") ra int: gần nhất, nửa thì lên | làm tròn lên | làm tròn xuống; chọn đúng kiểu quy định viết, chỉ được bỏ kieu khi làm tròn gần nhất tới 1 đồng). Ô trống có thể là "" hoặc None. Code gọn, dưới 150 dòng, ghi chú ngắn, không viết lời suy nghĩ, không in gì. Chỉ trả về một khối ```python.

## Đề bài
{de}

## Quy định
{quy_dinh}

## Dữ liệu
Các tập trong `dl`: {tap}. Chứng từ (chỉ có chữ ở dưới, không nằm trong `dl`): {chung_tu}.

{du_lieu}"""
VIEC_SAU = """- Bước sau có người khác THAO TÁC trên phần mềm theo {tep}, họ không đọc lại quy định. Tệp này phải là {{"viec": [...], "ket_luan": {{...}}}}: `viec` là từng thao tác phải làm, theo thứ tự, mỗi thao tác đủ giá trị phải điền (mã, số tiền, lý do, người nhận, thư được trả lời, nguyên văn nội dung). Bấm duyệt, từ chối, đóng, gửi thư báo đều là việc phải làm, mỗi việc một phần tử; chỉ đối tượng mà đề bảo để nguyên thì không có trong `viec`.{cac_loai} `ket_luan` là nội dung các tệp mà đề bắt nộp, nếu mọi thao tác đều thành công.
"""

LOI_NHAC_TEP = """Viết MỘT script Python hoàn chỉnh làm trọn công việc dưới đây rồi ghi tệp kết quả: {tep}. Dữ liệu đã in đủ ở dưới, không có lượt xem thêm; script tự mở tệp gốc để lấy số liệu, không chép tay bảng vào script, không sửa tệp gốc.
- Làm đúng từng vế của đề và quy định, cả ngoại lệ và thứ tự trước sau. Tính trên list dict trong bộ nhớ, mỗi dòng giữ số dòng gốc của nó; tính xong hết mới ghi. Đề có nhiều việc nối nhau thì mỗi việc sửa thẳng vào dòng trong bộ nhớ, để việc sau thấy giá trị mới.
- Dữ kiện nằm trong lời văn (thư, thông báo, mô tả dài) thì bạn tự đọc rồi ghi sẵn vào hằng số kèm mã hoặc số dòng, tên riêng chép đủ như trong bài; đừng viết regex tách câu. Hằng số chỉ ghi sự việc (ai, chức vụ, ngày, việc gì, cho mã nào, thời hạn, hạn mức), đừng ghi sẵn kết luận: quy định đòi điều kiện gì về người, ngày, số tiền, thư sau thay thư trước thì code xét từng điều kiện. Bài chỉ đọc rồi chép thì script không cần phần tính.
- Chữ gõ tay thì xét theo nghĩa cả câu, không dò từ khóa. Gặp giá trị ngoài dự liệu thì raise, đừng bỏ qua.
- Chữ của docx, PDF, bản scan, ảnh thì lấy bằng `doc_chu(tệp)`, không mở bằng open() và không dùng pdftotext. Nhiều tệp cùng loại thì duyệt cả thư mục, xét cả các cách viết khác nhau đã in ở dưới; tệp nào không tìm thấy mã, ngày hay dấu cần tìm thì raise kèm tên tệp và chữ của nó, không đếm rồi bỏ qua. Tệp gốc cần chép mà không có thì raise, không ghi tệp thay thế.
- Sửa một bảng tính có sẵn thì giữ nguyên mọi sheet và ô khác: dùng `sua_xlsx`, vì `ghi_xlsx` tạo tệp mới chỉ có một sheet. Số thì ghi kiểu số, không ghi thành chữ.
- Tên biến chỉ gồm chữ, số, gạch dưới (không có %). Định nghĩa hàm trước khi gọi. Cuối cùng in: số dòng đã đọc, số dòng bị loại theo từng lý do, và kết quả đã ghi.
Code gọn, ghi chú ngắn, không viết lời suy nghĩ. Chỉ trả về một khối ```python.

## Đề bài
{de}

## Quy định
{quy_dinh}

{thu_vien}

## Tệp trong container
{ds_tep}

## Dữ liệu
{du_lieu}
{khung}"""
KHUNG = """
## Bảng nghĩa phải điền
Script PHẢI bắt đầu bằng các dict dưới đây, chép đủ mọi khóa. Đọc nghĩa cả câu của từng khóa rồi điền tên nhóm mà quy định chia (tự đặt tên nhóm); cột nào không ảnh hưởng tới kết quả thì bỏ dict đó. Khóa đã bỏ khoảng trắng hai đầu nên tra bằng `str(x).strip()`. Trong script chỉ tra dict để quyết định, không tìm từ khóa trong chữ.
```python
{khung}
```"""
KHUNG_THU = """
## Bảng sự việc phải điền
Script PHẢI có bảng dưới đây, mỗi thư đúng một dòng, đủ mọi thư; thư có hai việc thì thêm dòng. Chỉ điền sự việc đọc được trong thư. `viec` là tên loại việc bạn đặt, thư không liên quan thì ghi "khong_lien_quan". Code duyệt SU_VIEC theo ngày và xét từng điều kiện của quy định trên các trường này; ngoài bảng này không ghi sẵn trạng thái cho mã nào.
```python
SU_VIEC = [
{dong}
]
```"""
DONG_THU = '    {{"tep": {tep}, "ngay": "", "chuc_vu_nguoi_gui": "", "viec": "", "cho_ma": "", "chi_tiet": {{}}}},  # chi_tiet: thời hạn, hạn mức, số tiền, người được ủy quyền... nếu thư có nêu'
SUA_TEP = """Script vừa rồi:
```python
{script}
```

Chạy xong, code kiểm thấy:
{loi}

Sửa đúng nguyên nhân, giữ nguyên phần còn lại. Trả về trọn script đã sửa trong một khối ```python."""

XEM_LAI = """Module vừa rồi:
```python
{script}
```

Nó chạy được, ra kết quả:
{ra}

Nhưng còn các chỗ sau, là nguồn chưa được dùng tới, việc còn thiếu thông tin, hoặc nhóm mục bị loại hẳn khỏi sổ:
{chua}

Trước khối code, với MỖI chỗ ở trên viết đúng một dòng: chỗ đó | chép nguyên văn cả câu quy định liên quan, kể cả phần nói câu ấy áp cho cái gì | áp cho mọi kết quả hay chỉ kết quả nào | giữ hay sửa. Rồi làm theo:
- Nguồn chưa dùng: xem nó có dữ kiện nào mà các nguồn đã dùng chưa có. Chỉ ghi lại cùng những sự việc đó (cùng mã, khác tên cột) thì giữ, khai vào KHONG_DUNG, đừng cộng thêm. Có mục mới thì gộp theo mã, không cộng thẳng.
- Giá trị quy định có nhắc mà script không xét riêng: tìm vế nhắc tới nó, kể cả phần trong ngoặc và phần "trừ", "riêng", rồi thêm vế đó. Thật sự không ảnh hưởng thì giữ.
- So bằng với chữ không có trong dữ liệu: sửa theo đúng giá trị thật.
- Dòng đã gán mã mà kết quả không nhắc tới: đề đòi ghi mã đó thì phải đưa mục ấy vào kết quả; không phải thao tác gì với nó không có nghĩa là không báo cáo nó.
- Cột trống ở mọi dòng: tìm chỗ tra sai mà sửa.
- Việc thiếu thông tin thì sửa cho đủ.
- Nhóm mục bị loại: tìm vế quy định loại nó, đọc xem vế đó nói cho MỌI kết quả hay chỉ cho một loại kết quả. Chỉ một loại thì vẫn ghi vào sổ, thêm cột, và chỉ lọc ở đúng kết quả đó.
Không có gì phải sửa thì khối ```python chỉ có đúng dòng `KHONG_DUNG = {{"tên nguồn": "lý do"}}` (không có nguồn nào cần khai thì để {{}}). Có chỗ phải sửa thì khối ```python gồm những hàm và hằng số phải sửa, mỗi thứ viết lại trọn vẹn; phần không nhắc tới được giữ nguyên."""
SUA = """Module vừa rồi:
```python
{script}
```

Chạy xong, code kiểm thấy:
{loi}

Trả về một khối ```python chỉ gồm những hàm và hằng số phải sửa, mỗi thứ viết lại trọn vẹn; phần không nhắc tới được giữ nguyên."""


def kieu(mem: Memory, plan: Plan, buoc: Buoc) -> str | None:
    """"so", "xet", "tep", hoặc None nếu bước không nên làm cách này: ít quy định, hoặc dữ liệu chưa tải đủ để code áp."""
    if la_bai_tep(mem, plan, buoc):
        return "tep"
    if not mem.da_tai or mem.thieu or buoc.loai != "tinh" or not lap_tinh.can_lap(lap_tinh.cac_ve(mem)):
        return None
    if any(n.trang_thai.startswith("CHƯA") for n in mem.nguon.values()):
        return None
    if not plan.sua_phan_mem and len(plan.buoc) == 1 and buoc.tep and not any(n.loai in ("bảng", "tệp kèm") for n in mem.nguon.values()):
        return "so"
    return "xet"


def la_bai_tep(mem: Memory, plan: Plan, buoc: Buoc) -> bool:
    """Bài chỉ có tệp, bước này tính ra luôn mọi tệp phải nộp, và mọi nguồn đã đọc được: viết một script là đủ, không cần xem thêm gì."""
    return (
        buoc.loai == "tinh" and bool(buoc.tep) and set(mem.dau_ra) <= set(buoc.tep) and not plan.sua_phan_mem and buoc is plan.buoc[-1]
        and any(n.loai == "bảng" for n in mem.nguon.values()) and all(n.loai not in ("phần mềm web", "màn hình") and not n.trang_thai.startswith("CHƯA") for n in mem.nguon.values())
    )


async def nhac_tep(mem: Memory, de: str, tep: list[str], environment: BaseEnvironment, deadline: float) -> str | None:
    """Lời nhắc viết trọn script cho bài chỉ có tệp; None nếu dữ liệu quá dài để đưa hết."""
    from .thuc_thi import _liet_ke, _nap_thu_vien

    thu_vien = await _nap_thu_vien(environment, deadline)  # chưa bước nào trước đó đưa co_ban.py vào container
    ma_de = next(iter(mem.nguon), None)
    bang = [n.ten for n in mem.nguon.values() if n.loai == "bảng"]
    try:
        ra = json.loads(await chay(environment, f"python3 /tmp/cong_cu/doc.py --khung {' '.join(map(shlex.quote, bang))}", min(30, deadline - time.monotonic())))
    except Exception:
        return None
    if len(ra["chu"]) > TRAN_BANG:
        return None
    ma_bang = {n.ma for n in mem.nguon.values() if n.loai == "bảng"}
    ds_tep = (await _liet_ke(environment, deadline))[0]
    for them in (huong_dan.nhat_ky(de), huong_dan.theo_nghe(de)):
        thu_vien += f"\n\n{them}" if them else ""
    quy_dinh = "\n\n".join(m.day_du() for m in mem.muc.values() if not m.bi_thay_boi and m.nguon != ma_de and m.nguon not in ma_bang)
    khung = KHUNG.format(khung="\n".join(ra["khung"])) if ra["khung"] else ""
    # Nhiều tệp chữ cùng thư mục là hộp thư, tập biên bản: thiếu một cái là sai một mục mà không ai thấy.
    thu_muc: dict[str, list[str]] = {}
    for n in mem.nguon.values():
        if n.loai == "văn bản" and n.ma != ma_de:
            thu_muc.setdefault(n.ten.rpartition("/")[0], []).append(n.ten.rpartition("/")[2])
    # Thư mục lẫn cả PDF, ảnh là kho tài liệu để script duyệt, không phải hộp thư.
    lan = {n.ten.rpartition("/")[0] for n in mem.nguon.values() if n.loai in ("pdf", "ảnh")}
    if thu := [t for tm, ds in thu_muc.items() if tm not in lan and len(ds) >= 4 for t in sorted(ds)]:
        khung += KHUNG_THU.format(dong="\n".join(DONG_THU.format(tep=json.dumps(t, ensure_ascii=False)) for t in thu))
    return LOI_NHAC_TEP.format(
        tep=", ".join(tep), de=de.strip(), quy_dinh=quy_dinh or "Nằm cả trong đề bài.", thu_vien=thu_vien, ds_tep=ds_tep, du_lieu=ra["chu"], khung=khung,
    )


async def them_bang(mem: Memory, environment: BaseEnvironment, deadline: float) -> dict[str, dict[str, Any]]:
    """Đổi các bảng trong tệp của bài và tệp kèm thành tập cùng chỗ với dữ liệu web. Trả về {tên tập: mô tả}."""
    if not any(n.ten.lower().endswith((".xlsx", ".xlsm", ".csv", ".tsv")) for n in mem.nguon.values()):
        return {}
    try:
        for p in (_HERE / "quet.py", _HERE.parent / "cong_cu" / "tach_bang.py"):
            await asyncio.wait_for(environment.upload_file(p, f"/tmp/cong_cu/{p.name}"), 20)
        return json.loads((await chay(environment, f"python3 /tmp/cong_cu/tach_bang.py {DU_LIEU} /app {DU_LIEU}/tep", min(40, deadline - time.monotonic()))).strip().splitlines()[-1])
    except Exception:
        return {}


def loi_nhac(mem: Memory, de: str, tep: list[str], kieu: str = "so", bang: dict[str, dict[str, Any]] | None = None, viec_sau: bool = False, viec_de: list[str] = ()) -> tuple[str, list[str]]:
    """(lời nhắc, các chứng từ mà module phải dùng hoặc khai là không liên quan)."""
    ma_de = next(iter(mem.nguon), None)
    con = [m for m in mem.muc.values() if not m.bi_thay_boi and m.nguon != ma_de]
    # Bảng đã thành tập thì dùng mô tả của tập, khỏi in hai lần.
    da_doi = {b["tep"] for b in (bang or {}).values()}
    dl = [m for m in con if m.loai in ("du_lieu", "ket_qua") and not (m.nguon in mem.nguon and mem.nguon[m.nguon].ten in da_doi)]
    chu_dl = [m.nguyen_van for m in dl] + [b["mo_ta"] for b in (bang or {}).values()]
    tap = ", ".join(t for c in chu_dl for t in re.findall(r"^Tập (`[^`]+`): \d+ mục", c))
    chung = {
        "tap": tap, "tep": ", ".join(f"{json.dumps(p, ensure_ascii=False)}: ..." for p in tep), "de": de.strip(),
        "quy_dinh": "\n\n".join(m.day_du() for m in con if m not in dl and m.loai != "du_lieu"), "du_lieu": "\n\n".join(chu_dl),
    }
    if kieu == "so":
        return LOI_NHAC.format(**chung), []
    # Mỗi chứng từ kèm các tên khác mà module có thể gọi nó: mã mục chứa nó, dãy số trong tên tệp.
    chung_tu = [
        "|".join([ten := n.ten.rsplit("/", 1)[-1], *re.findall(r"(?<=[ ,])[\w-]*\d[\w-]*(?=,|$)", n.tom_tat), *re.findall(r"\d{4,}", ten)])
        for n in mem.nguon.values() if n.loai == "tệp kèm" and n.ten not in da_doi
    ]
    return LOI_NHAC_XET.format(**chung, chung_tu=", ".join(x.split("|")[0] for x in chung_tu) or "không có", viec_sau=VIEC_SAU.format(tep=tep[0], cac_loai=f" Các loại việc đề đòi: {'; '.join(viec_de)}." if viec_de else "") if viec_sau else ""), chung_tu


def lay_script(chu: str, ham: tuple[str, ...] = HAM["so"]) -> str | None:
    khoi = re.findall(r"```(?:python)?\s*\n(.*?)```", chu, re.S)
    if not ham:  # script trọn vẹn: khối dài nhất, không có khối nào thì không nhận
        return max(khoi, key=len) if khoi else None
    s = khoi[-1] if khoi else chu
    return s if all(f"def {h}(" in s for h in ham) else None


def thay(cu: str, moi: str) -> str:
    """Bỏ khỏi module cũ các hàm, hằng số mà bản sửa viết lại, rồi nối bản sửa vào cuối. Làm theo dòng chứ không phân tích cú pháp, vì chỗ phải sửa có khi chính là lỗi cú pháp."""
    ten = lambda d: m[1] or m[2] if (m := re.match(r"(?:def (\w+)|([A-Za-z_]\w*) *=(?!=))", d)) else None
    bo = {ten(d) for d in moi.splitlines()} - {None, "KHONG_DUNG"}
    moi = re.sub(r"^KHONG_DUNG *= *", "KHONG_DUNG |= ", moi, flags=re.M)  # lý do đã khai ở bản trước vẫn còn giá trị
    ra, dang_bo = [], False
    for d in cu.splitlines():
        if d[:1].strip() and d[0] not in ")]}#":
            dang_bo = ten(d) in bo
        if not dang_bo:
            ra.append(d)
    return "\n".join(ra).rstrip() + f"\n\n\n{moi}"


async def viet(tin: list[dict[str, Any]], *, client: AsyncOpenAI, pool: ModelPool, model: list[str], trajectory: TrajectoryLogger, deadline: float, goc_gio: float | None = None, kieu: str = "so", cu: str = "") -> str | None:
    """Một request viết module, hoặc sửa module `cu`: hàm, hằng số nào được viết lại thì thay cái cùng tên. Chờ `model[0]` khi hết hạn mức thay vì đổi ngay sang model yếu hơn như phần còn lại của harness."""
    bat_dau = time.monotonic()
    con, hong = list(model), 0
    while con and deadline - time.monotonic() > 10:
        if len(con) > 1 and time.monotonic() - bat_dau > CHO_MODEL:
            con.pop(0)
        try:
            # Câu trả lời hỏng thường là lặp một đoạn tới khi bị cắt: hỏi lại y nguyên dễ lặp tiếp nên nới nhiệt độ.
            res = await pool.send(client, con[0], deadline=deadline, messages=tin, temperature=0.6 if hong else 0.2, max_tokens=MAX_TOKENS, stream=False)
        except openai.RateLimitError:
            if len(con) == 1 and time.monotonic() - bat_dau > CHO_TOI_DA:
                return None
            await asyncio.sleep(min(NHIP_CHO, max(0.0, deadline - time.monotonic())))
            continue
        except (openai.APIConnectionError, openai.InternalServerError):
            if len(con) > 1:
                con.pop(0)
            else:
                await asyncio.sleep(2)
            continue
        except openai.APIStatusError:
            con.pop(0)
            continue
        chu = (res.choices[0].message.content or "") if res.choices else ""
        script = lay_script(chu, HAM[kieu])
        if script is None and cu and "```" in chu and re.search(r"^(?:def |[A-Z_]+ *=)", va := next(iter(re.findall(r"```(?:python)?\s*\n(.*?)```", chu, re.S)[-1:]), ""), re.M):
            script = thay(cu, va)
        # Module coi như một lời gọi công cụ, để log có cả đầu ra khi áp nó.
        trajectory.record_response(step=len(trajectory.steps) + 1, model=con[0], response=res, tool_calls=[{"id": CHAY[kieu], "name": CHAY[kieu], "arguments": "{}"}] if script else [], elapsed_sec=time.monotonic() - (goc_gio or bat_dau))
        if script:
            return script
        hong += 1
        if hong > 1:  # model mạnh được hỏi lại một lần; model yếu hơn không đáng thử
            return None
    return None


async def lam(
    mem: Memory, buoc: Buoc, *, de: str, environment: BaseEnvironment, client: AsyncOpenAI, pool: ModelPool, model: list[str],
    trajectory: TrajectoryLogger, deadline: float, dau_vao: dict[str, Any] | None = None, goc_gio: float | None = None, kieu: str = "so", viec_sau: bool = False, viec_de: list[str] = (),
) -> str | None:
    """Kết quả của bước (đầu ra của code áp quy tắc) nếu mọi phép kiểm đều đạt, None nếu không làm được cách này.

    `viec_sau`: còn bước thao tác phía sau, nên kết quả phải là danh sách việc đủ để làm theo.
    """
    if deadline - time.monotonic() < GIAY_TOI_THIEU:
        return None
    tep = [BANG_XET, *(p for p in buoc.tep if p.startswith("/app/output"))] if viec_sau or not buoc.tep else buoc.tep
    bang = await them_bang(mem, environment, deadline) if kieu == "xet" else {}
    nhac, chung_tu = (await nhac_tep(mem, de, tep, environment, deadline), []) if kieu == "tep" else loi_nhac(mem, de, tep, kieu, bang, viec_sau, viec_de)
    if nhac is None:
        return None
    try:  # phép soát trong container cần chữ của quy định để biết vế nào bị bỏ quên
        quy_dinh = "\n\n".join([de, *(m.day_du() for m in mem.muc.values() if not m.bi_thay_boi and m.loai not in ("du_lieu", "ket_qua"))])
        await chay(environment, f"cat > {DU_LIEU}_quy_dinh.txt <<'__QUY_DINH__'\n{quy_dinh[:30000]}\n__QUY_DINH__", 15)
    except Exception:
        pass
    tin = [{"role": "user", "content": nhac}]
    truoc = ""
    duoc = None  # kết quả dùng được đang có; lần viết lại hỏng thì giữ nó
    for _ in range(LAN_VIET):
        if deadline - time.monotonic() < GIAY_TOI_THIEU:
            return duoc
        script = await viet(tin, client=client, pool=pool, model=model, trajectory=trajectory, deadline=deadline, goc_gio=goc_gio, kieu=kieu, cu="" if kieu == "tep" else truoc)
        if script is None:
            return duoc
        script = chua_ten(script)
        ra, loi = await ap(script, tep, environment, deadline, kieu, chung_tu)
        if not loi and not viec_sau:
            loi += await verify.check(environment, dau_vao, de, deadline)
        trajectory.record_tool_results([{"tool_call_id": CHAY[kieu], "name": CHAY[kieu], "output": "\n".join(dict.fromkeys([ra, *loi]))}], elapsed_sec=time.monotonic() - (goc_gio or 0))
        if kieu == "tep" and not loi and duoc is None and (loi_khung := soat_khung(nhac, script)):
            duoc, tot = ra, script  # chạy được rồi: chỉ nhờ xem lại một lần, hỏng thì giữ bản này
            tin = [tin[0], {"role": "user", "content": SUA_TEP.format(script=script, loi="\n".join(loi_khung)[:4000])}]
            continue
        if not loi:
            chua = [x.removeprefix(XEM) for x in ra.splitlines() if x.startswith(XEM)]
            if duoc is not None or not chua:
                return ra
            duoc, truoc, tot = ra, script, script
            tin = [tin[0], {"role": "user", "content": XEM_LAI.format(script=script, ra=ra[max(ra.rfind("Kết quả:"), ra.rfind("Tra sổ:"), 0):][:3000], chua="\n".join(f"- {x}" for x in chua))}]
            continue
        if duoc is not None:
            await ap(tot, tep, environment, deadline, kieu, chung_tu)  # bản sửa hỏng đã xóa tệp kết quả: chạy lại bản trước
            return duoc
        truoc = script
        tin = [tin[0], {"role": "user", "content": (SUA_TEP if kieu == "tep" else SUA).format(script=script, loi="\n".join(loi)[:4000])}]
    return duoc


def soat_khung(nhac: str, script: str) -> list[str]:
    """Chỗ trong khung mà script bỏ trống, bỏ sót, hoặc điền rồi không dùng; tệp đọc sai cách."""
    loi = []
    if m := re.search(r"""latin-?1|iso-8859-1|errors\s*=\s*['"](?:ignore|replace)['"]|pdftotext""", script):
        loi.append(f"Script đọc tệp bằng `{m[0]}`: tệp không phải chữ sẽ ra rác hoặc trống mà không báo lỗi. Lấy chữ bằng `doc_chu(tệp)`, tệp nào thiếu thông tin thì raise.")
    try:
        cay = ast.parse(script)
    except SyntaxError:
        return []
    dung = [n.id for n in ast.walk(cay) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)]
    for g in (n for n in cay.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)):
        ten = g.targets[0].id
        if ten.startswith("NGHIA_") and isinstance(g.value, ast.Dict):
            trong = [k.value for k, v in zip(g.value.keys, g.value.values) if isinstance(k, ast.Constant) and isinstance(v, ast.Constant) and v.value in ("", None)]
            if trong:
                loi.append(f"{ten} còn khóa chưa điền nhóm: {trong}. Đọc nghĩa từng khóa rồi điền, nhóm bình thường cũng phải có tên.")
        if (ten == "SU_VIEC" or ten.startswith("NGHIA_")) and ten not in dung:
            loi.append(f"{ten} đã điền nhưng code không dùng tới.")
    if thieu := [t for t in re.findall(r'^    {"tep": ("[^"]+")', nhac, re.M) if json.loads(t) not in script]:
        loi.append(f"SU_VIEC thiếu {', '.join(thieu)}.")
    return loi


def chua_ten(script: str) -> str:
    """Model hay viết biến "phần trăm phạt" thành `%_phat`: đổi tên lại nếu nhờ vậy mà script hết lỗi cú pháp."""
    moi = re.sub(r"%_(?=\w)", "pt_", script)
    try:
        ast.parse(script)
        return script
    except SyntaxError:
        pass
    try:
        ast.parse(moi)
        return moi
    except SyntaxError:
        return script


async def ap(script: str, tep: list[str], environment: BaseEnvironment, deadline: float, kieu: str = "so", chung_tu: list[str] = ()) -> tuple[str, list[str]]:
    """Chạy module trên dữ liệu đã tải. Trả về (đầu ra, các lỗi)."""
    giay = min(60.0, deadline - time.monotonic())
    ds = " ".join(map(shlex.quote, tep))
    them = f" --chung-tu {' '.join(map(shlex.quote, chung_tu))}" if chung_tu else ""
    # Xóa kết quả của lần trước, kẻo lần này không ghi mà vẫn tưởng là có.
    goi = f"python3 {SCRIPT} 2>&1 || echo 'CHƯA ĐẠT: script lỗi, xem ở trên'" if kieu == "tep" else f"python3 /tmp/cong_cu/{CHAY[kieu]}.py {SCRIPT} {DU_LIEU} {ds}{them} 2>&1"
    lenh = f"rm -f {ds}; cat > {SCRIPT} <<'__QUY_TAC__'\n{script}\n__QUY_TAC__\ntimeout {max(5, int(giay) - 3)} {goi}; for p in {ds}; do [ -s \"$p\" ] || echo \"CHƯA ĐẠT: chưa ghi tệp $p\"; done; python3 /tmp/cong_cu/tep_that.py {ds} 2>/dev/null"
    try:
        ra = await chay(environment, lenh, giay)
    except Exception as exc:
        return "", [f"không chạy được: {exc}"]
    i = ra.find("CHƯA ĐẠT: ")
    if i < 0:
        return ra, []
    return ra, [ra[-2500:] + await _chu_tep_loi(ra[-2500:], environment, deadline) if kieu == "tep" else ra[i:]]


async def _chu_tep_loi(loi: str, environment: BaseEnvironment, deadline: float) -> str:
    """Chữ của tệp mà thông báo lỗi nhắc tới: không nhìn thấy nó thì model chỉ sửa mò."""
    ten = list(dict.fromkeys(re.findall(r"[\w./-]+\.(?:pdf|png|jpe?g|docx|txt|eml|html?)\b", loi)))[:3]
    if not ten or "Error" not in loi:
        return ""
    lenh = f"cd /tmp/cong_cu && python3 - {' '.join(map(shlex.quote, ten))} <<'__CHU_LOI__'\n{_CHU_LOI}\n__CHU_LOI__"
    try:
        return await chay(environment, lenh, min(15, deadline - time.monotonic()))
    except Exception:
        return ""


_CHU_LOI = """
import os, sys
from co_ban import doc_chu
moi = [os.path.join(d, f) for d, _, fs in os.walk("/app") if not d.startswith("/app/output") for f in fs]
for ten in sys.argv[1:]:
    for p in [p for p in moi if p.endswith("/" + ten.lstrip("/"))][:1]:
        try:
            print(f"\\nChữ của {p}, nguyên văn:\\n{doc_chu(p)[:1500]}")
        except Exception as e:
            print(f"\\n{e}")
"""
