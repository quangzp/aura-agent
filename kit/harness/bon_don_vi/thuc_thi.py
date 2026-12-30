"""Đơn vị thực thi: làm trọn một bước bằng công cụ trong container rồi báo cáo.

Mỗi bước là một hội thoại mới, chỉ có gói dữ liệu của bước đó. Lời báo "xong" chỉ được nhận khi code đã kiểm
tệp kết quả và model đã nhìn lại đúng nội dung cuối cùng của tệp.
"""
from __future__ import annotations

import asyncio
import json
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import verify
from . import doi_soat, huong_dan, lap_tinh, thu_nguon
from ..context import compact_history
from ..errors import ErrorTracker
from ..llm import create_completion
from ..tools import _PYTHONPATH, TOOLS, execute_tool, truncate_text
from .plan import co_phan_mem, to_tien
from .suy_luan import in_buoc, ma_can

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Goi, Memory
    from .plan import Buoc, Plan
    from .suy_luan import ChiDan

TRAN_LUOT = 18
# Phần mềm phải mở và gửi từng trang nên cần nhiều lượt hơn.
TRAN_LUOT_WEB = 30
# Còn chừng này lượt thì nhắc chốt kết quả.
LUOT_CHOT = 4
# Bước còn chừng này giây thì cũng nhắc chốt.
GIAY_CHOT = 60.0
# Chừng này lượt mà mới chỉ đọc, chưa chạy script nào, thì nhắc bắt tay vào làm.
LUOT_DOC = 3
# Số lần cho model nhìn lại tệp kết quả. Bước mà code đã so được với phần mềm thì không cần nhìn lại nữa.
TRAN_SOI = 1
TRAN_CHU_TEP = 3_000
RUT_GON_TOKEN = 24_000
# Lời hệ thống và gói dữ liệu của bước: không bao giờ rút gọn.
DAU_HOI_THOAI = 2
TRAN_DOC_KEM = 18_000
_GOC = Path(__file__).resolve().parents[1]
_CO_BAN = _GOC / "cong_cu" / "co_ban.py"
# Phần đầu của tệp trung gian đưa kèm vào kết quả bước, để bước sau biết cấu trúc mà không phải mở ra xem.
TRAN_DAU_TEP = 4_000
# Việc được và không được làm của từng loại bước khi bài có phần mềm.
LUAT_WEB = {
    "doc": "Bước này chỉ ĐỌC phần mềm: không gửi, sửa, duyệt gì. Lấy đủ mọi trang, mọi mục và chi tiết từng mục mà đề nhắc tới, rồi lưu trọn ra tệp. `ket_qua` nói rõ tệp nào có khóa hoặc cột nào, bao nhiêu mục.",
    "tinh": "Bước này chỉ QUYẾT ĐỊNH và ghi tệp: không gửi, sửa, duyệt gì trên phần mềm. Dữ liệu của bước trước nằm trong tệp đã nêu; thiếu thì được mở thêm trang để đọc.",
    "ghi": "Bước này THAO TÁC trên phần mềm theo đúng quyết định của bước trước, làm đủ mọi việc đề đòi. Mở một mục xem biểu mẫu, gửi thử một mục, thấy đúng thì gửi các mục còn lại trong MỘT lần bằng `gui.py --loat`; mỗi thao tác chỉ gửi một lần. Không phải mở lại từng trang để kiểm: khi báo cáo, code tự tải lại phần mềm và so. Tệp kết quả ghi theo điều đã làm được thật.",
}
LUAT_TRA_CUU = "Bài này chỉ tra cứu: không gửi, sửa, duyệt gì trên phần mềm. Tự lấy dữ liệu bằng script, tính luôn và ghi tệp kết quả."
DA_TAI = " Code đã tải sẵn dữ liệu của phần mềm thành tệp JSON, nêu trong phần dữ liệu của bước: script đọc thẳng các tệp đó, đừng mở lại từng trang."
CHAN_GUI = "Error (shell): bước này không được gửi gì lên phần mềm. Ở đây chỉ đọc bằng trang.py. Đề bắt buộc phải gửi mà không có bước nào khác làm thì báo `bat_thuong`."
_CAP = re.compile(r"[^=]{1,40}? *= *[^=]{1,80}")
TRANG_THAI = ("xong", "chua_xong", "bat_thuong")
_CO_SAN = ("shell", "write_file", "view_image", "read_document")
_LUC_CHOT = ("shell", "write_file", "bao_cao")


def _ham(ten: str, mo_ta: str, tham_so: dict[str, Any], can: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": ten, "description": mo_ta, "parameters": {"type": "object", "properties": tham_so, "required": can}}}


_CHUOI = {"type": "array", "items": {"type": "string"}}
CONG_CU = [t for t in TOOLS if t["function"]["name"] in _CO_SAN]
CONG_CU_NHO = [
    _ham("nho_tim", "Tìm trong memory của bài theo từ khóa; trả về mã các mục khớp.", {"tu_khoa": {"type": "string"}}, ["tu_khoa"]),
    _ham("nho_xem", "Mở nguyên văn một mục memory theo mã, ví dụ #Q03.", {"ma": {"type": "string"}}, ["ma"]),
]
BAO_CAO = _ham(
    "bao_cao", "Báo cáo và kết thúc bước. Chỉ gọi khi việc của bước đã làm xong, hoặc chắc chắn không làm tiếp được.",
    {
        "trang_thai": {"type": "string", "enum": list(TRANG_THAI), "description": "xong: đủ và đúng. chua_xong: còn phần chưa làm được. bat_thuong: quy định hoặc dữ liệu mâu thuẫn, thiếu thứ bắt buộc nên không thể quyết."},
        "ket_qua": {"type": "string", "description": "Kết quả ngắn gọn mà bước sau cần: số liệu, quyết định, đường dẫn tệp."},
        "bang_chung": {**_CHUOI, "description": "Điều đã thấy trong đầu ra chứng tỏ kết quả đúng."},
        "gia_dinh_sai": {**_CHUOI, "description": "Giả định của bước hóa ra không đúng."},
        "phat_hien_moi": {**_CHUOI, "description": "Điều mới thấy có thể ảnh hưởng bước sau."},
    },
    ["trang_thai", "ket_qua"],
)

HE_THONG = f"""Bạn là người thực thi một bước trong công việc văn phòng, làm trong container Linux bằng công cụ được cấp. Chỉ làm đúng bước này.

1. Tính toán, so ngày, lọc, sắp xếp và tạo tệp đều bằng script Python, không tính nhẩm. Việc nào thư viện `co_ban` có thì dùng, đừng viết lại. Script đọc bảng tra hay tệp dữ liệu thì in số mục đã đọc được và vài mục mẫu, thấy đúng rồi mới tính tiếp. Gộp nhiều việc vào một script để đỡ tốn lượt; script dài thì ghi ra tệp trong /tmp rồi chạy.
2. Quy định và bảng nhỏ đã trích nguyên văn bên dưới, không cần mở lại từng tệp để đọc. Script tự mở tệp gốc để lấy số liệu; bảng tra đã tách sẵn thì lấy bằng `doc_bang_tra()`, không chép tay vào script và không tự tách lại. Chữ lấy từ PDF hay có nhiều cột trên một dòng: dùng `re.findall`, đừng tách theo dòng.
3. Quy định có nhiều điều kiện, ngoại lệ hay thứ tự ưu tiên thì viết đủ từng điều vào script. Điều kiện dựa vào NGHĨA của chữ gõ tay (ghi chú, trạng thái) thì lấy mọi giá trị khác nhau của cột, tự đọc rồi xếp từng giá trị vào nhóm bằng một dict trong script; gặp giá trị ngoài dict thì báo lỗi. Đừng dò từ khóa. Bỏ dòng nào thì in số dòng bị bỏ theo từng lý do.
4. Có nhiều khả năng mà chưa biết cái nào đúng (bảng mã, định dạng ngày, cách hiểu một cột) thì thử riêng từng khả năng trên cả tệp, in kết quả ra so rồi mới chọn. Không trộn các khả năng với nhau.
5. Script chạy không lỗi chưa phải là đúng: nhìn kết quả, đối chiếu với quy định, chữ phải đọc được thành lời.
6. Không sửa tệp đầu vào. Chuỗi cố định đề cho sẵn thì dùng nguyên văn.
7. Container không có mạng ngoài, đã có openpyxl, không có requests, pandas, xxd (dùng `od`). `python3 /tmp/cong_cu/doc.py TỆP` xem nhanh xlsx, docx, csv. `read_document` chỉ cần cho PDF chưa tách được chữ.
8. Xong thì gọi `bao_cao`."""

# Mô tả đưa cho model; phải khớp cong_cu/co_ban.py.
THU_VIEN = """## Thư viện `co_ban` (dùng ngay: `from co_ban import *`)
Chỉ làm việc cơ học và không đoán: giá trị không rõ thì ValueError. Chọn bảng mã, chọn dòng, áp quy định là việc của script.
- doc_csv(tệp, bang=None, ma="utf-8-sig", ngan="," (tệp .tsv là tab), tieu_de=True) -> list dict chuỗi nguyên văn, kèm `_tep` (tên tệp), `_dong` (số dòng trong tệp, dòng đầu = 1), `_loi` ("" nếu ổn; có byte không giải mã được hoặc lệch số ô thì nói rõ). `bang`: tên một bảng tra (phần đầu tên cũng được nếu chỉ khớp một bảng), để giải mã tệp không phải UTF-8.
- doc_xlsx(tệp, sheet=None, vung="A10:G67", tieu_de=True) -> list dict giữ kiểu của ô, kèm `_dong`; ô trống là None. tieu_de=False thì khóa là "A", "B"... Hỏi cột không có (kể cả bằng .get) thì KeyError.
- doc_chu(tệp) -> chữ của tệp bất kỳ: txt, docx, PDF, kể cả bản scan và ảnh PNG đã chép sẵn chữ; bảng trong bản scan có dạng "ô | ô | ô" mỗi dòng. Tệp chưa có chữ thì ValueError.
- doc_bang_tra() -> {tên bảng: {khóa: giá trị}} đã tách từ tài liệu. giai_ma(bytes, "tên bảng") -> chữ, khớp 2 byte trước rồi 1 byte; byte lạ thành U+FFFD.
- doi_ngay(x, thu_tu="dmy") -> datetime.date từ 05/03/2026, 5-3-2026, 2026-03-05, "ngày 05 tháng 03 năm 2026" hoặc ô ngày; ngày không có thật thì ValueError. ngay_sau(chữ, "Ngày phê duyệt cuối") -> ngày đứng ngay sau nhãn đó trong một đoạn chữ, viết kiểu nào cũng được.
- doi_ten(x, {tên phụ: tên chuẩn}) -> tên chuẩn; x đã là tên chuẩn thì giữ nguyên, tên lạ thì ValueError. Dữ liệu thường ghi lẫn cả hai kiểu tên, nên lọc bằng `if x in bảng` là mất dòng.
- doi_thang(x) -> chữ "YYYY-MM" từ 3/2026, T03/2026, Tháng 3/2026, tháng 3 năm 2026, ô ngày. So tháng trước sau thì phải đổi rồi mới so: chữ "09/2026" lại lớn hơn "02/2027".
- doi_tien(x) -> int từ "1.250.000 đ", "1,250,000" hoặc số; ô trống, None, "-" thì ValueError nên phải xét trước. lam_tron(x, don_vi, kieu="gan" | "len" | "xuong") -> int: gần nhất, nửa thì lên | làm tròn lên | làm tròn xuống; chọn đúng kiểu quy định viết, chỉ được bỏ kieu khi làm tròn gần nhất tới 1 đồng.
- ghi_csv(tệp, list dict, cot=[...], tieu_de=True), ghi_xlsx(tệp, list dict, cot=[...], sheet=...), ghi_json(tệp, dữ liệu): tự tạo thư mục, chỉ lấy các cột nêu tên.
- sua_xlsx(nguồn, đích, sheet, {"D5": 12}): chép tệp và chỉ đổi các ô đó."""
# Chỉ đưa thêm khi bài có phần mềm web.
THU_VIEN_WEB = """
- doc_trang(url, het=False) -> dict: tải một trang hay API web (GET, tự gửi cookie), không cần tự tách HTML. `bang`: mọi bảng của trang, mỗi bảng là list dict theo tiêu đề cột, ô trống là "" (tiêu đề không dùng được thì list list); `chu`: list dòng chữ ngoài bảng; `link`: list (chữ, địa chỉ đầy đủ); `json`: dữ liệu nếu trang trả JSON; `tep`: nơi lưu nếu là PDF, ảnh. het=True: nối đủ các trang của bảng phân trang. Cần nhiều trang chi tiết thì `doc_nhieu_trang(list địa chỉ)` -> list dict cùng thứ tự, tải song song vài nghìn trang trong khoảng nửa phút, không cần sleep. In thử `chu` và `bang` của một trang trước khi lấy số từ nó."""
DUNG_DOC_TRANG = "\n- `trang.py` để bạn nhìn một trang; còn script cần số liệu từ trang web thì `from co_ban import doc_trang, doi_tien` rồi lấy từ `doc_trang(url)['bang']`. Đừng tự viết urllib, regex hay bộ tách HTML."
_KHONG_CHI_DAN = "Không có chỉ dẫn riêng. Bạn tự áp quy định trong dữ liệu của bước."
SOI = """Chưa kết thúc. Đây là nội dung tệp kết quả đang có trên đĩa:

{tep}

Xem như bạn đang kiểm bài của người khác: từng giá trị có đọc được và hợp lý không, đủ mục chưa, có đúng từng quy định và ngoại lệ không, đúng tên cột và định dạng không. Có chỗ sai thì tìm nguyên nhân rồi sửa. Đúng hết thì gọi `bao_cao` lại."""
DOI_CHIEU = """Chưa kết thúc. Code vừa tải lại phần mềm và so với lúc đầu bài.

Đã đổi thật:
{doi}
{chua}{lech}
Việc nào đề bắt làm mà chưa có trong phần "Đã đổi thật" thì làm nốt ngay, nhiều việc cùng loại thì dùng `gui.py --loat`; việc đã có thì không gửi lại. Mục nào đổi sai thì sửa nếu phần mềm cho phép. Tệp kết quả phải khớp với điều đã làm được. Xong hết, hoặc đúng ra phải như vậy, thì gọi `bao_cao` lại."""
CHI_DOC = "\n[Mấy lượt vừa rồi chỉ đọc. Quy định và dữ liệu đã có đủ ở trên; lượt tới hãy viết và chạy script tạo kết quả, thiếu gì thì script in ra.]"
CHOT = "Còn {n} lượt, lượt cuối chỉ để gọi `bao_cao`. Ghi kết quả ra tệp theo đúng định dạng; phần nào chưa làm được thì nói rõ khi báo cáo."
CHOT_GIO = "Sắp hết giờ. Làm nốt việc bắt buộc còn thiếu, ghi tệp kết quả rồi gọi `bao_cao` ngay; không kiểm lại những gì đã kiểm."
NHAC_CONG_CU = "Hãy gọi công cụ để làm tiếp, hoặc gọi `bao_cao` nếu bước đã xong."
BI_CAT = "Lượt vừa rồi bị cắt vì quá dài nên chưa thực hiện gì. Viết ngắn lại: chia script thành nhiều tệp nhỏ, đọc dữ liệu từ tệp gốc thay vì chép vào script."

_XEM_TEP = r"""
import csv, hashlib, json, os, sys
ra = {}
for p in json.loads(sys.argv[1]):
    if os.path.isdir(p):
        # Kết quả là thư mục: nội dung là danh sách tệp bên trong.
        ds = sorted(os.path.join(d, f) for d, _, fs in os.walk(p) for f in fs)
        chu = "\n".join(f"{os.path.relpath(x, p)} ({os.path.getsize(x)} byte)" for x in ds)
        ra[p] = {"byte": len(ds), "so": len(ds), "ma": hashlib.sha1(chu.encode()).hexdigest(), "chu": chu[:20000]}
        continue
    if not os.path.isfile(p):
        ra[p] = None
        continue
    b = open(p, "rb").read()
    so, chu = None, ""
    try:
        if p.lower().endswith(".xlsx"):
            import openpyxl
            wb = openpyxl.load_workbook(p)
            for ws in wb:
                chu += f"[sheet {ws.title}]\n" + "\n".join(f"{i}: " + " | ".join("" if v is None else str(v) for v in r) for i, r in enumerate(ws.iter_rows(values_only=True), 1)) + "\n"
            if len(wb.worksheets) == 1:
                so = max(0, sum(any(v is not None for v in r) for r in wb.worksheets[0].iter_rows(values_only=True)) - 1)
        else:
            chu = b.decode("utf-8-sig")
            if p.lower().endswith(".json"):
                d = json.loads(chu)
                ds = [v for v in d.values() if isinstance(v, list)] if isinstance(d, dict) else []
                so = len(d) if isinstance(d, list) else len(ds[0]) if len(ds) == 1 else None
            elif p.lower().endswith(".csv"):
                so = max(0, sum(any(r) for r in csv.reader(chu.splitlines())) - 1)
    except Exception as e:
        chu = chu or f"(không đọc được dạng chữ: {type(e).__name__})"
    ra[p] = {"byte": len(b), "so": so, "ma": hashlib.sha1(b).hexdigest(), "chu": chu[:20000]}
print(json.dumps(ra))
"""

# Liệt kê tệp trong /app và tách sẵn chữ của PDF, để model khỏi mất mỗi tệp một lượt.
_LIET_KE = r"""
import json, os, re, subprocess
tep = sorted(os.path.join(d, f) for d, _, fs in os.walk("/app") if not d.startswith("/app/output") for f in fs)
try:
    chep = json.load(open("/tmp/chu_chep.json", encoding="utf-8"))
except Exception:
    chep = {}
dong = []  # [đường dẫn, byte, nhãn, tệp chữ]
for i, p in enumerate(tep):
    them, ra = "", ""
    if p in chep and os.path.exists(chep[p][0]):
        them, ra = chep[p][2], chep[p][0]
    elif p.lower().endswith(".pdf") and i < 200:
        ra = "/tmp/chu/" + os.path.relpath(p, "/app").replace("/", "_") + ".txt"
        os.makedirs("/tmp/chu", exist_ok=True)
        subprocess.run(["pdftotext", "-layout", p, ra], capture_output=True, timeout=10)
        if os.path.exists(ra) and len(open(ra, encoding="utf-8", errors="replace").read().split()) > 20:
            them = "chữ đã tách"
        else:
            # Tệp chữ trống dễ làm script tưởng là đã đọc.
            if os.path.exists(ra):
                os.remove(ra)
            them, ra = "bản scan, đọc bằng read_document", ""
    elif p.lower().endswith((".csv", ".txt", ".json", ".md", ".tsv", ".xml", ".html")):
        try:
            open(p, "rb").read().decode("utf-8")
        except UnicodeDecodeError:
            them = "KHÔNG phải UTF-8: mở dạng bytes, chữ hiện ở terminal hay trong phần dữ liệu không phải chữ thật"
    dong.append([p, os.path.getsize(p), them, ra])
# Nhiều tệp cùng kiểu tên thì gộp một dòng.
nhom = {}
for d in dong:
    nhom.setdefault((os.path.dirname(d[0]) + "/" + re.sub(r"\d+", "#", os.path.basename(d[0])), d[2]), []).append(d)
in_ra = []
for (mau, them), ds in nhom.items():
    if len(ds) >= 4:
        chu = f": {ds[0][3][:-len(os.path.basename(ds[0][0])) - 4]}{os.path.basename(mau)}.txt" if ds[0][3] else ""
        in_ra.append(f"- {mau}: {len(ds)} tệp, # là {', '.join('_'.join(re.findall(chr(92) + 'd+', os.path.basename(d[0]))) for d in ds[:60])}" + (f" ({them}{chu})" if them else ""))
    else:
        in_ra += [f"- {p} ({b} byte{'; ' + t if t else ''}{': ' + r if r else ''})" for p, b, t, r in ds]
print("\n".join(in_ra[:40]))
if len(in_ra) > 40:
    print(f"(và {len(in_ra) - 40} dòng nữa)")

def bang_tra(chu):
    # Bảng là các dòng gồm toàn ô "khóa = giá trị" nằm dưới một dòng tiêu đề, có thể qua trang.
    ra, ten = {}, ""
    for dong in re.split(r"[\n\f]", chu):
        o = [x for x in re.split(r"\s{2,}|\t", dong.strip()) if x]
        cap = [re.fullmatch(r"([^=]{1,40}?) *= *([^=]{1,80})", x) for x in o]
        if o and all(cap):
            ra.setdefault(ten, []).extend(c.groups() for c in cap)
        elif o:
            ten = dong.strip()[:80]
            if "=" in dong and ten not in ra:
                ra[ten] = [None]  # dòng lẫn chữ với cặp: không chắc đủ nên bỏ bảng này
    return {k: dict(v) for k, v in ra.items() if None not in v and len(v) >= 10 and len(dict(v)) == len(set(v))}

bang = {}
for p in tep + [os.path.join("/tmp/chu", f) for f in (sorted(os.listdir("/tmp/chu")) if os.path.isdir("/tmp/chu") else [])]:
    if p.lower().endswith((".txt", ".md")):
        bang.update(bang_tra(open(p, encoding="utf-8", errors="replace").read()))
if bang:
    json.dump(bang, open("/tmp/bang_tra.json", "w", encoding="utf-8"), ensure_ascii=False)
    print("=====")
    for k, v in bang.items():
        print(f"- {k!r}: {len(v)} cặp, ví dụ " + ", ".join(f"{a!r}: {b!r}" for a, b in list(v.items())[:3]))
"""
# In mọi tệp chữ nhỏ, trừ tệp vừa đọc.
_DOC_KEM = r"""
import os, sys
bo, tran = sys.argv[1], int(sys.argv[2])
tep = sorted(os.path.join(d, f) for g in ("/app", "/tmp/chu") for d, _, fs in os.walk(g) if not d.startswith("/app/output") for f in fs if f.lower().endswith((".csv", ".txt", ".json", ".md", ".tsv")))
for p in tep:
    b = open(p, "rb").read()
    try:
        chu = b.decode("utf-8")
    except UnicodeDecodeError:
        chu = "(byte gốc, không phải UTF-8)\n" + "\n".join(repr(x) for x in b.split(b"\n")[:15])
    if p == bo or len(chu) > tran or p.startswith("/tmp/chu/") and p[:-4].endswith((".txt", ".md", ".csv", ".json")):
        continue
    tran -= len(chu)
    print(f"--- {p}\n{chu}")
"""
# Lệnh chỉ in một tệp ra: cat, od, head... hoặc doc.py.
_MOT_TEP = re.compile(r"\s*(?:cat|head|tail|od|xxd|hexdump|python3 /tmp/cong_cu/doc\.py)\s[^;&<>]*?((?:/app/(?!output/)|/tmp/chu/)[^\s'\"|;&<>]+)[^;&<>]*")


@dataclass
class BaoCao:
    buoc: str
    trang_thai: str
    ket_qua: str = ""
    bang_chung: list[str] = field(default_factory=list)
    gia_dinh_sai: list[str] = field(default_factory=list)
    phat_hien_moi: list[str] = field(default_factory=list)
    # Do code điền, không phải lời của model.
    loi_kiem: list[str] = field(default_factory=list)
    luot: int = 0
    het_luot: bool = False


async def _xem_tep(environment: BaseEnvironment, tep: list[str], deadline: float) -> dict[str, Any] | None:
    """Trạng thái từng tệp trong container; None nếu không kiểm được."""
    if not tep:
        return {}
    lenh = f"{_PYTHONPATH}python3 - {shlex.quote(json.dumps(tep))} <<'__XEM_TEP__'\n{_XEM_TEP}\n__XEM_TEP__"
    try:
        r = await environment.exec(f"bash -c {shlex.quote(lenh)}", timeout_sec=max(1, min(30, int(deadline - time.monotonic()))))
        kq = json.loads((r.stdout or "").strip().splitlines()[-1])
        return kq if isinstance(kq, dict) else None
    except Exception:
        return None


async def _liet_ke(environment: BaseEnvironment, deadline: float) -> tuple[str, str]:
    """(danh sách tệp, mô tả các bảng tra đã tách); tách luôn chữ PDF ra /tmp/chu."""
    try:
        r = await environment.exec(f"bash -c {shlex.quote(f"python3 - <<'__LIET_KE__'\n{_LIET_KE}\n__LIET_KE__")}", timeout_sec=max(1, min(30, int(deadline - time.monotonic()))))
        tep, _, bang = (r.stdout or "").partition("=====\n") if r.return_code == 0 else ("", "", "")
        return tep.strip(), bang.strip()
    except Exception:
        return "", ""


async def _nap_web(environment: BaseEnvironment, deadline: float) -> str:
    """Đưa script xem trang và gửi biểu mẫu vào container; trả về hướng dẫn dùng, "" nếu không nạp được."""
    het = max(1, min(20, int(deadline - time.monotonic())))
    try:
        await environment.exec("mkdir -p /tmp/cong_cu", timeout_sec=het)
        for ten in ("trang.py", "gui.py"):
            await asyncio.wait_for(environment.upload_file(_GOC / "cong_cu" / ten, f"/tmp/cong_cu/{ten}"), het)
        return "\n\n" + (_GOC / "ky_nang" / "web.md").read_text(encoding="utf-8").strip() + DUNG_DOC_TRANG
    except Exception:
        return ""


async def _nap_thu_vien(environment: BaseEnvironment, deadline: float) -> str:
    """Đưa co_ban.py vào container; trả về mô tả cho model, "" nếu không nạp được."""
    het = max(1, min(20, int(deadline - time.monotonic())))
    try:
        await environment.exec("mkdir -p /tmp/cong_cu", timeout_sec=het)
        await asyncio.wait_for(environment.upload_file(_CO_BAN, "/tmp/cong_cu/co_ban.py"), het)
        r = await environment.exec(f"bash -c {shlex.quote(_PYTHONPATH + 'python3 -c "import co_ban"')}", timeout_sec=het)
        return THU_VIEN if r.return_code == 0 else ""
    except Exception:
        return ""


def _rut_bang_tra(chu: str, bang: str) -> str:
    """Bỏ thân những bảng code đã tách sẵn: model lấy bằng doc_bang_tra(), không cần thấy từng cặp ở mọi lượt."""
    ten = {m[1] or m[2]: m[3] for m in re.finditer(r"^- (?:'(.*?)'|\"(.*?)\"): (\d+) cặp", bang, re.M)}
    ra: list[str] = []
    trong = None
    for dong in chu.split("\n"):
        o = [x for x in re.split(r"\s{2,}|\t", dong.strip()) if x]
        if trong and o and all(_CAP.fullmatch(x) for x in o):
            if trong != "đã rút":
                ra.append(f"(bảng {ten[trong]} cặp, lấy bằng doc_bang_tra()[{trong!r}])")
                trong = "đã rút"
            continue
        trong = dong.strip() if dong.strip() in ten else None
        ra.append(dong)
    return "\n".join(ra)


async def _doc_kem(environment: BaseEnvironment, bo: str, deadline: float) -> str:
    try:
        lenh = f"python3 - {shlex.quote(bo)} {TRAN_DOC_KEM} <<'__DOC_KEM__'\n{_DOC_KEM}\n__DOC_KEM__"
        r = await environment.exec(f"bash -c {shlex.quote(lenh)}", timeout_sec=max(1, min(20, int(deadline - time.monotonic()))))
        return (r.stdout or "").strip() if r.return_code == 0 else ""
    except Exception:
        return ""


def _tep_vua_doc(ten: str, tho: str) -> str | None:
    """Đường dẫn nếu lời gọi chỉ để in một tệp chữ ra xem."""
    try:
        args = json.loads(tho or "{}")
    except ValueError:
        return None
    if not isinstance(args, dict):
        return None
    if ten in ("read_document", "read_file"):
        return str(args.get("path") or "") or None
    m = _MOT_TEP.fullmatch(str(args.get("command") or "")) if ten == "shell" else None
    return m[1] if m else None


def _ke_doi(kq: dict[str, Any]) -> str:
    dong = [f"- `{t}`: {json.dumps(x, ensure_ascii=False)[:500]}" for t, ds in kq["doi"].items() for x in ds[:15]]
    return "\n".join(dong)[:6000] or "- (không có gì đổi)"


def _loi_tep(buoc: Buoc, tep: dict[str, Any]) -> list[str]:
    loi = [f"chưa có tệp {p}" for p in buoc.tep if tep.get(p) is None]
    loi += [f"tệp {p} rỗng" for p in buoc.tep if tep.get(p) and not tep[p]["byte"]]
    if buoc.so_muc is not None and len(buoc.tep) == 1 and (t := tep.get(buoc.tep[0])) and t["so"] is not None and t["so"] != buoc.so_muc:
        loi.append(f"tệp {buoc.tep[0]} có {t['so']} mục, kế hoạch dự kiến {buoc.so_muc}")
    return loi


def _de_cua_buoc(de: str, mem: Memory, buoc: Buoc) -> str:
    """Đề để verify.check đối chiếu, bỏ các tệp kết quả thuộc bước khác."""
    for p in sorted(set(mem.dau_ra) - set(buoc.tep), key=len, reverse=True):
        de = de.replace(p, "")
    return de


def _chuoi(v: Any) -> list[str]:
    v = [v] if isinstance(v, str) else v if isinstance(v, list) else []
    return [str(x).strip() for x in v if str(x).strip()]


def _loi_nhac(de: str, plan: Plan, buoc: Buoc, goi: Goi, chi_dan: ChiDan | None, tep: str, bang: str, thu_vien: str, luat: str, lam_lai: str, tron_bai: bool) -> str:
    theo_id = {b.id: b for b in plan.buoc}
    truoc = [f"- {k}: {theo_id[k].muc_tieu}{f' (tệp: {', '.join(theo_id[k].tep)})' if theo_id[k].tep else ''}" for k in theo_id if k in to_tien(buoc, theo_id)]
    phan = ["## Bước của bạn\n" + in_buoc(buoc) + (f"\n{luat}" if luat else "")]
    if lam_lai:
        phan.append(f"## Lần làm trước của bước này chưa đạt\n{lam_lai}\nXem lại tệp và trạng thái đang có trước; phần đã làm được thì giữ, thao tác đã gửi thì không gửi lại.")
    # Dạng kết quả nằm trong đề, thiếu là ghi sai định dạng.
    phan.append(f"## Đề bài{'' if tron_bai else ' (để biết bối cảnh và dạng kết quả; bạn chỉ làm bước nêu trên)'}\n{de.strip()}")
    if truoc:
        phan.append("## Các bước đã xong trước đó\n" + "\n".join(truoc))
    phan.append("## Chỉ dẫn\n" + (chi_dan.chu() if chi_dan else _KHONG_CHI_DAN))
    if tep:
        phan.append(f"## Tệp có trong container\n{tep}")
    if thu_vien:
        phan.append(thu_vien + (THU_VIEN_WEB if luat else ""))
    if bang:
        phan.append(f"## Bảng tra đã tách sẵn, lấy bằng doc_bang_tra() hoặc tham số `bang`\nKhóa và giá trị đều là chuỗi. Đã đủ mọi cặp trong tài liệu.\n{bang}")
    phan.append(goi.chu)
    return "\n\n".join(phan)


async def lam_buoc(
    mem: Memory, plan: Plan, buoc: Buoc, *, de: str, environment: BaseEnvironment, client: AsyncOpenAI, pool: ModelPool, model: str,
    model_chon: str, trajectory: TrajectoryLogger, deadline: float, chi_dan: ChiDan | None = None, dau_vao: dict[str, Any] | None = None,
    model_doc: str | None = None, tran_luot: int | None = None, goc_gio: float | None = None, lam_lai: str = "",
    thay_de: bool = False, model_so: str | None = None,
) -> BaoCao:
    """Làm trọn một bước và ghi kết quả vào memory.

    `dau_vao` là `verify.snapshot` chụp lúc đầu bài, để biết tệp đầu vào có bị sửa không. `model_doc` chép chữ PDF scan.
    `goc_gio` là mốc 0 của thời gian ghi trong log. `lam_lai` kể lần làm trước hỏng ở đâu.
    `model_so`: model viết script ghi sổ ở lượt ngay sau khi bị đòi.
    `thay_de`: đưa nguyên đề và cả memory dù plan có nhiều bước.
    """
    bat_dau = goc_gio or time.monotonic()
    web, tron_bai = co_phan_mem(mem), thay_de or len(plan.buoc) == 1
    tran_luot = tran_luot or (TRAN_LUOT_WEB if web else TRAN_LUOT)
    huong_dan_web = await _nap_web(environment, deadline) if web else ""
    (ds_tep, bang), thu_vien = await _liet_ke(environment, deadline), await _nap_thu_vien(environment, deadline)

    # Nhiều quy định thì script tính phải theo kiểu ghi sổ (lap_tinh.py). Bài sửa phần mềm xét từng yêu cầu, không cộng số liệu.
    ve = lap_tinh.cac_ve(mem) if thu_vien and buoc.tep and not plan.sua_phan_mem and (tron_bai or buoc.loai == "tinh") else {}
    lap_truoc = lap_tinh.can_lap(ve)

    def rut(chu: str) -> str:
        return _rut_bang_tra(chu, bang) if bang and thu_vien else chu

    theo_tep = "".join(f"\n\n{x}" for x in huong_dan.chon(de, [n.ten for n in mem.nguon.values() if n.ten.startswith("/app/")]))
    goi = await mem.chon_goi(ca_bai=tron_bai, rut=rut, can_biet=buoc.can_biet, can_du_lieu=ma_can(mem, plan, buoc), client=client, pool=pool, model=model_chon, deadline=deadline, trajectory=trajectory)
    cong_cu = [*CONG_CU, *([lap_tinh.CONG_CU] if lap_truoc else []), *(CONG_CU_NHO if goi.chua_dua else []), BAO_CAO]
    co = {t["function"]["name"] for t in cong_cu}
    tin: list[dict[str, Any]] = [{"role": "system", "content": HE_THONG + (lap_tinh.HUONG_DAN if lap_truoc else "") + theo_tep + huong_dan_web}, {"role": "user", "content": _loi_nhac(de, plan, buoc, goi, chi_dan, ds_tep, bang, thu_vien, (LUAT_WEB[buoc.loai] if plan.sua_phan_mem else LUAT_TRA_CUU) + (DA_TAI if mem.da_tai else "") if web else "", lam_lai, tron_bai)}]
    de_buoc = _de_cua_buoc(de, mem, buoc)
    loi_lap = ErrorTracker()
    doc_cache: dict[tuple[str, int], str] = {}
    doc_counts: dict[str, int] = {}
    da_soi: list[Any] = []
    lap = nhac_loi = da_lam = nhac_gio = False
    da_lap = da_doi_chieu = False
    doi_chieu = web and mem.da_tai and plan.sua_phan_mem and buoc.loai == "ghi"
    so_ep = so_chan = luot_so = 0
    # Script tạo ra tệp kết quả: (đường dẫn, nội dung lúc gửi). Đường dẫn trống nếu chạy thẳng trong lệnh.
    script_kq = ("", "")
    da_doi_soat: list[str] = []
    con_lech: list[str] = []

    def con_gio() -> bool:
        return luot < tran_luot - LUOT_CHOT and deadline - time.monotonic() > 2 * GIAY_CHOT

    def doi_so(dau: str) -> str:
        nonlocal luot_so
        luot_so = luot + 1
        return lap_tinh.nhac(dau, ve)

    # Bài có phần mềm chia nhiều bước, mỗi bước chỉ cần dữ liệu trong gói nên không kèm mọi tệp.
    da_doc_kem = web
    truoc: Any = None
    prompt = luot = 0

    async def soat_quy_dinh(tep: dict[str, Any]) -> list[str] | None:
        """Các vế quy định chưa thấy script làm; None nếu không đối chiếu được, hoặc script chưa đổi từ lần trước."""
        duong, script = script_kq
        if duong:
            try:  # agent có thể đã sửa thẳng tệp script
                r = await environment.exec(f"cat {shlex.quote(duong)}", timeout_sec=10)
                script = r.stdout if r.return_code == 0 and (r.stdout or "").strip() else script
            except Exception:
                pass
        script = script.split(lap_tinh.KIEM_SO.strip().split("\n")[0])[0].rstrip()
        if script in da_doi_soat:
            return None
        da_doi_soat.append(script)
        bang_qd = "\n\n".join(m.day_du() for m in mem.muc.values() if m.loai in doi_soat.LOAI and m.ma not in ve and not m.bi_thay_boi and mem.nguon[m.nguon].loai != "đề")
        return await doi_soat.doi_soat(
            script, ve, {p: t["chu"] for p, t in tep.items() if t}, de=de, bang=bang_qd[:doi_soat.TRAN_BANG], client=client, pool=pool, model=model,
            deadline=min(deadline - GIAY_CHOT, time.monotonic() + doi_soat.GIAY), trajectory=trajectory,
        )

    async def nhan(args: dict[str, Any]) -> tuple[str, BaoCao | None]:
        """Kiểm lời báo cáo; trả lời lại model nếu chưa nhận."""
        nonlocal nhac_loi, so_chan, da_doi_chieu, con_lech
        if args.get("trang_thai") not in TRANG_THAI or not str(args.get("ket_qua") or "").strip():
            return f"Error (bao_cao): cần `trang_thai` ({' | '.join(TRANG_THAI)}) và `ket_qua`.", None
        bc = BaoCao(buoc.id, args["trang_thai"], str(args["ket_qua"]).strip(), *(_chuoi(args.get(k)) for k in ("bang_chung", "gia_dinh_sai", "phat_hien_moi")), luot=luot)
        if bc.trang_thai != "xong":
            return "Đã nhận báo cáo.", bc
        if lap_truoc and not da_lap and so_chan < lap_tinh.TRAN_CHAN and con_gio():
            so_chan += 1
            return doi_so(lap_tinh.CHUA_LAP), None
        tep = await _xem_tep(environment, buoc.tep, deadline)
        loi = _loi_tep(buoc, tep or {}) if tep is not None else []
        loi += [x for x in await verify.check(environment, dau_vao, de_buoc, deadline) if not any(p in x for p in buoc.tep if tep and tep.get(p) is None)]
        het = luot >= tran_luot
        if loi and not nhac_loi and not het:
            nhac_loi = True
            return "Chưa kết thúc, kiểm tra tự động thấy:\n" + "\n".join(f"- {x}" for x in loi) + "\nSửa rồi gọi `bao_cao` lại. Nếu đúng ra phải như vậy thì gọi lại và nói lý do trong `ket_qua`.", None
        if doi_chieu and not da_doi_chieu and not het and (kq := await thu_nguon.doi_chieu(environment, de, buoc.tep, deadline)):
            da_doi_chieu = True
            # Mọi việc đã thấy dấu vết và tệp đúng như kết luận đã xét: không cần hỏi lại model.
            if kq["co_viec"] and not kq["chua"] and not kq["lech"]:
                bc.loi_kiem = loi
                bc.bang_chung.append("code đã tải lại phần mềm và thấy đủ các việc")
                return "Đã nhận báo cáo.", bc
            chua = "\nChưa thấy dấu vết của các việc này:\n" + "\n".join(f"- {json.dumps(v, ensure_ascii=False)[:600]}" for v in kq["chua"][:20]) + "\n" if kq["chua"] else ""
            lech = f"\nTệp {', '.join(kq['lech'])} đang có:\n" + "\n".join(truncate_text(tep[p]["chu"], TRAN_CHU_TEP) for p in kq["lech"] if (tep or {}).get(p)) + f"\nkhác với kết luận của bước quyết định:\n{json.dumps(kq['ket_luan'], ensure_ascii=False)[:TRAN_CHU_TEP]}\n" if kq["lech"] else ""
            if not kq["co_viec"]:
                lech += "\nTệp kết quả đang có:\n" + "\n".join(f"--- {p}\n{truncate_text(t['chu'], TRAN_CHU_TEP)}" for p, t in (tep or {}).items() if t) + "\n"
            return DOI_CHIEU.format(doi=_ke_doi(kq), chua=chua, lech=lech), None
        ban = {p: t["ma"] for p, t in (tep or {}).items() if t}
        # Nhiều quy định thì đối chiếu từng vế với script; làm được thì khỏi để agent tự soi bài của mình.
        da_soat = False
        if ban and lap_truoc and da_lap and script_kq[1] and not het and len(da_doi_soat) < doi_soat.TRAN_DOI and any(p.startswith("/app/output") for p in buoc.tep):
            if (lech := await soat_quy_dinh(tep or {})) is not None:
                con_lech = lech
                da_soat = True
                if lech and con_gio():
                    return doi_soat.TRA_LAI.format(loi="\n".join(lech)), None
        if da_doi_soat and con_lech:
            bc.bang_chung.append(f"đối chiếu quy định còn {len(con_lech)} chỗ agent giữ nguyên")
        # Kiến thức nghề không nằm trong quy định của bài nên vẫn phải soi.
        if (da_soat or con_lech) and not huong_dan.theo_nghe(de):
            da_soi.append(ban)
        # Dữ liệu vừa tải về thì không có gì để soi bằng mắt.
        if ban and not da_doi_chieu and buoc.loai != "doc" and ban not in da_soi and len(da_soi) < TRAN_SOI and not het:
            da_soi.append(ban)
            return (f"{ban_nghe}\n\n" if (ban_nghe := huong_dan.theo_nghe(de)) else "") + SOI.format(tep="\n\n".join(f"--- {p}{f' ({tep[p]['so']} mục)' if tep[p]['so'] is not None else ''}\n{truncate_text(tep[p]['chu'], TRAN_CHU_TEP)}" for p in ban)) + (lap_tinh.SOI_THEM if da_lap else ""), None
        bc.loi_kiem = loi
        # Thiếu tệp hoặc tệp rỗng thì chắc chắn chưa xong, dù model nói gì.
        if tep is not None and any(not (tep.get(p) or {}).get("byte") for p in buoc.tep):
            bc.trang_thai = "chua_xong"
        return "Đã nhận báo cáo.", bc

    async def mot_cong_cu(ten: str, tho: str) -> tuple[Any, BaoCao | None]:
        nonlocal da_doc_kem, da_lap, so_chan, script_kq
        if ten in ("bao_cao", "nho_tim", "nho_xem") and ten in co:
            try:
                args = json.loads(tho or "{}")
            except ValueError as exc:
                return f"Error ({ten}): JSON tham số không hợp lệ: {exc}", None
            if not isinstance(args, dict):
                return f"Error ({ten}): tham số phải là JSON object.", None
            if ten == "bao_cao":
                return await nhan(args)
            return (mem.tim(str(args.get("tu_khoa") or "")) if ten == "nho_tim" else mem.xem(str(args.get("ma") or "").strip())), None
        if ten not in co and ten != "read_file":
            return f"Error: không có công cụ {ten!r}; chỉ dùng {', '.join(sorted(co))}.", None
        if web and buoc.loai != "ghi" and "gui.py" in tho:
            return CHAN_GUI, None
        if ten == "tinh":
            try:
                args = json.loads(tho or "{}")
                assert isinstance(args["script"], str) and args["script"].strip()
            except Exception:
                return "Error (tinh): cần JSON có `script` là toàn bộ script Python.", None
            ghi_ket_qua = any(Path(p).name in args["script"] for p in buoc.tep)
            if ghi_ket_qua and not lap_tinh.co_so(args["script"]) and so_chan < lap_tinh.TRAN_CHAN and con_gio():
                so_chan += 1
                return doi_so(lap_tinh.CHUA_LAP), None
            ra, _ = await execute_tool("write_file", json.dumps({"path": lap_tinh.SCRIPT, "content": args["script"] + (lap_tinh.KIEM_SO if ghi_ket_qua else "")}), environment, deadline)
            if ra.startswith("Error"):
                return ra, None
            ra, _ = await execute_tool("shell", json.dumps({"command": f"python3 {lap_tinh.SCRIPT}", "timeout_sec": 120}), environment, deadline)
            if not ghi_ket_qua:
                return ra + doi_so(lap_tinh.MOI_XEM), None  # mới dò dữ liệu, chưa tính
            if lap_tinh.CHUA_DAT in ra and so_chan < lap_tinh.TRAN_CHAN and con_gio():
                so_chan += 1
                return ra + doi_so(lap_tinh.GHI_LAI), None
            da_lap = True
            script_kq = (lap_tinh.SCRIPT, args["script"])
            return ra + lap_tinh.XONG, None
        # Script viết cả tệp kết quả qua công cụ khác cũng phải ghi sổ. Chỉ chặn vài lần, để model không kẹt nếu nó có lý do làm khác.
        if lap_truoc and ten in ("shell", "write_file") and "import " in tho and any(Path(p).name in tho for p in buoc.tep) and lap_tinh.tu_ghi(tho):
            if lap_tinh.co_so(tho):
                da_lap = True
                try:
                    a = json.loads(tho)
                    script_kq = (str(a["path"]), str(a["content"])) if ten == "write_file" else ("", _script_trong_lenh(str(a["command"])))
                except (ValueError, KeyError, TypeError):
                    pass
            elif so_chan < lap_tinh.TRAN_CHAN and con_gio():
                so_chan += 1
                return doi_so(lap_tinh.CHUA_LAP), None
        # Model hay dùng read_document cho cả tệp chữ.
        if ten == "read_document" and (m := re.search(r'"path"\s*:\s*"([^"]+\.(?:csv|txt|md|json|xlsx|docx))"', tho)):
            ten, tho = "read_file", json.dumps({"path": m[1]})
        ra, _ = await execute_tool(ten, tho, environment, deadline, client=client, model=model_doc or model_chon, trajectory=trajectory, doc_cache=doc_cache, doc_counts=doc_counts, pool=pool)
        if isinstance(ra, list):  # bỏ câu nhắc dùng `note`, đơn vị này không có sổ ghi chú
            ra = [{**x, "text": x["text"].split("\n")[0]} if x.get("type") == "text" else x for x in ra]
        # Model này mở mỗi tệp một lượt dù đã có nội dung, nên lần đầu đưa luôn mọi tệp chữ nhỏ.
        elif not da_doc_kem and (p := _tep_vua_doc(ten, tho)):
            da_doc_kem = True
            if kem := await _doc_kem(environment, p, deadline):
                ra += f"\n[Kèm luôn các tệp chữ còn lại, không cần mở lại]\n{kem}\n[Đã đủ các tệp chữ. Lượt tới viết script.]"
        return (rut(ra) if isinstance(ra, str) else ra), None

    while luot < tran_luot and deadline - time.monotonic() > 5:
        luot += 1
        duoc = co if luot <= tran_luot - LUOT_CHOT else _LUC_CHOT if luot < tran_luot else ("bao_cao",)
        if lap_truoc and not web and not da_lap and so_ep < lap_tinh.TRAN_EP and luot > lap_tinh.LUOT_XEM and con_gio():
            so_ep += 1
            duoc = ("tinh",)
            if so_ep == 1:
                tin.append({"role": "user", "content": doi_so(lap_tinh.EP_LAP)})
                luot_so = luot
        if lap_truoc and web and not da_lap and luot == lap_tinh.LUOT_XEM_WEB + 1:
            tin.append({"role": "user", "content": doi_so(lap_tinh.NHAC_WEB)})
            luot_so = luot
        if luot == tran_luot - LUOT_CHOT + 1:
            nhac = CHOT.format(n=LUOT_CHOT)
            if tin[-1]["role"] == "user":
                tin[-1]["content"] += f"\n\n{nhac}"
            else:
                tin.append({"role": "user", "content": nhac})
        if not nhac_gio and luot > 1 and deadline - time.monotonic() < GIAY_CHOT and tin[-1]["role"] == "tool":
            nhac_gio = True
            tin.append({"role": "user", "content": CHOT_GIO})
        if prompt > RUT_GON_TOKEN:
            duoi = tin[DAU_HOI_THOAI:]
            compact_history(duoi, keep_recent_tools=6, keep_images=True)
            tin[DAU_HOI_THOAI:] = duoi
        try:
            res, dung = await create_completion(client, model=model_so if model_so and luot == luot_so else model, messages=tin, tools=[t for t in cong_cu if t["function"]["name"] in duoc], deadline=deadline, temperature=0.7 if lap else 0.1, pool=pool)
        except Exception as exc:
            return await _ket_thuc(mem, buoc, BaoCao(buoc.id, "chua_xong", f"hết giờ hoặc không gọi được model ({type(exc).__name__}) trước khi báo cáo", luot=luot, het_luot=True), environment, deadline)
        prompt = getattr(getattr(res, "usage", None), "prompt_tokens", 0) or 0
        chon = res.choices[0]
        cat = chon.finish_reason == "length"
        goi_ham = [] if cat else [(c.id, c.function.name, c.function.arguments or "") for c in chon.message.tool_calls or []]
        trajectory.record_response(step=len(getattr(trajectory, "steps", ())) + 1, model=dung, response=res, tool_calls=[{"id": i, "name": t, "arguments": a} for i, t, a in goi_ham], elapsed_sec=time.monotonic() - bat_dau)
        if not goi_ham:
            tin += [{"role": "assistant", "content": (chon.message.content or "")[:1500]}, {"role": "user", "content": BI_CAT if cat else NHAC_CONG_CU}]
            continue
        tin.append({"role": "assistant", "content": chon.message.content, "tool_calls": [{"id": i, "type": "function", "function": {"name": t, "arguments": _json_hop_le(a)}} for i, t, a in goi_ham]})
        ra_het: list[Any] = []
        bao_cao: BaoCao | None = None
        for i, ten, tho in goi_ham:
            # Model hay gọi lại công cụ cũ dù lượt này không đưa.
            ra, bc = (lap_tinh.EP_LAP, None) if duoc == ("tinh",) and ten != "tinh" else await mot_cong_cu(ten, tho)
            bao_cao = bao_cao or bc
            ra_het.append(ra)
            tin.append({"role": "tool", "tool_call_id": i, "content": ra})
        ghi = [" ".join(x["text"] for x in r if x.get("type") == "text") if isinstance(r, list) else r for r in ra_het]
        if bao_cao is None:
            nay = ([(t, a) for _, t, a in goi_ham], ghi)
            lap = nay == truoc
            truoc = nay
            them = "\n[Bạn vừa lặp lại y hệt lệnh trước và nhận cùng kết quả. Hãy đổi cách làm.]" if lap else loi_lap.add([(a, r) for (_, _, a), r in zip(goi_ham, ra_het)])
            da_lam = da_lam or any(t in ("write_file", "tinh") or (t == "shell" and "python" in a and "doc.py" not in a) for _, t, a in goi_ham)
            if not them and not da_lam and not lap_truoc and buoc.loai != "doc" and buoc.tep and luot == LUOT_DOC:
                them = CHI_DOC
            if them and isinstance(tin[-1]["content"], str):
                tin[-1]["content"] += them
                ghi[-1] += them
        trajectory.record_tool_results([{"tool_call_id": i, "name": t, "output": r} for (i, t, _), r in zip(goi_ham, ghi)], elapsed_sec=time.monotonic() - bat_dau)
        if bao_cao is not None:
            return await _ket_thuc(mem, buoc, bao_cao, environment, deadline)
    return await _ket_thuc(mem, buoc, BaoCao(buoc.id, "chua_xong", "hết lượt hoặc hết giờ trước khi báo cáo", luot=luot, het_luot=True), environment, deadline)


def _script_trong_lenh(lenh: str) -> str:
    """Script Python nằm trong heredoc của một lệnh shell; "" nếu không tách được."""
    m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n\1\b", lenh, re.S)
    return m[2] if m else ""


def _json_hop_le(tho: str) -> str:
    """Tham số hỏng mà gửi lại nguyên văn thì cổng từ chối cả hội thoại."""
    try:
        return tho if isinstance(json.loads(tho or ""), dict) else "{}"
    except ValueError:
        return "{}"


async def _ket_thuc(mem: Memory, buoc: Buoc, bc: BaoCao, environment: BaseEnvironment, deadline: float) -> BaoCao:
    """Ghi kết quả vào memory cho bước sau; kiểm tệp nếu bước dừng mà chưa kiểm."""
    tep = await _xem_tep(environment, buoc.tep, deadline)
    if bc.trang_thai == "chua_xong" and not bc.loi_kiem and tep is not None:
        bc.loi_kiem = _loi_tep(buoc, tep)
        if bc.het_luot and buoc.tep and not bc.loi_kiem:
            bc.ket_qua = "đã tạo đủ tệp, hết lượt hoặc hết giờ khi đang kiểm lại"
    dong = [f"[{bc.trang_thai}] {bc.ket_qua}"]
    if buoc.tep:
        dong.append(f"Tệp: {', '.join(buoc.tep)}")
    dong += [f"{ten}: {'; '.join(ds)}" for ten, ds in (("Code kiểm thấy", bc.loi_kiem), ("Giả định sai", bc.gia_dinh_sai), ("Phát hiện mới", bc.phat_hien_moi)) if ds]
    dong += [f"Đầu tệp {p}:\n{t['chu'][:TRAN_DAU_TEP]}{' ...(còn nữa, mở tệp để lấy đủ)' if len(t['chu']) > TRAN_DAU_TEP else ''}" for p, t in (tep or {}).items() if t and p.startswith("/tmp/")]
    mem.them_ket_qua(buoc.id, f"Kết quả {buoc.id}: {buoc.muc_tieu[:80]}", "\n".join(dong))
    return bc
