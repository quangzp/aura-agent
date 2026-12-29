"""Mục lục các tệp của bài: harness tự lập ở đầu bài (không gọi model), rồi điền dần khi có người đọc thật.

Mục lục chỉ giúp chọn tệp và thấy tệp còn sót; không có tóm tắt viết sẵn, vì lúc đầu chưa biết đề cần gì.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment

# Mặc định tắt cho tới khi đo xong; tách khỏi HARNESS_SUBAGENT để đo riêng được.
ENABLED = "1" in (os.environ.get("HARNESS_MUC_LUC"), os.environ.get("HARNESS_CHON_TEP"))
MIN_FILES = 6
MAX_FILES = 300
MAX_BYTES = 5 * 1024 * 1024
PATH = "/tmp/muc_luc.md"
BUILD_TIMEOUT_SEC = 30
UPLOAD_TIMEOUT_SEC = 10.0
SUMMARY_CHARS = 300
_DATA_MARK = "=====MUC_LUC====="

NOTE = f"""

## Mục lục tệp
`{PATH}` liệt kê {{n}} tệp của bài: loại, độ dài, dòng đầu, có bản chữ chưa, ai đã đọc, tìm thấy gì. Xem mục lục trước khi mở tệp (`cat`, dài thì `grep`).
Dòng đầu và phần tìm thấy chỉ để chọn tệp, không thay cho đọc; quy định luôn đọc nguyên văn từ tệp gốc. Trước khi ghi kết quả, xem lại mục lục để biết còn sót tệp nào."""

HEAD = """# Mục lục {n} tệp
Bản chữ `doc_chu`: /tmp/doc_chu/<đường dẫn tệp, bỏ / đầu, thay / và dấu cách bằng _>.txt. Bản chữ `doc_text`: /tmp/doc_text/<đường dẫn tệp, thay / bằng _>.txt.
Cột "đã đọc" chỉ ghi sub-agent, read_document, view_image; không ghi tệp đọc bằng lệnh shell.
"""

_SCRIPT = r"""
import json, os, re, subprocess, sys, tarfile, zipfile
from concurrent.futures import ThreadPoolExecutor
sys.path[:0] = ["/tmp/cong_cu", "/tmp/cong_cu/thu_vien.zip"]
import doc

req = json.loads(sys.argv[1])

def muc(p):
    kich, duoi = os.path.getsize(p), p.rsplit(".", 1)[-1].lower() if "." in os.path.basename(p) else "không đuôi"
    m = {"tep": p, "loai": duoi, "dai": f"{kich} byte", "dau": "", "chu": "", "kich": kich}
    if p.lower().endswith(doc.ANH):
        return {**m, "loai": f"ẢNH {duoi}"}
    if kich > req["max_bytes"]:
        return m
    if p.lower().endswith((".tar", ".tar.gz", ".tgz")):
        try:
            with tarfile.open(p) as t:
                ten = [i.name for i in t if i.isfile()]
            return {**m, "loai": "gói nén tar", "dai": f"{len(ten)} tệp bên trong", "dau": ten[0][:60] if ten else ""}
        except (tarfile.TarError, OSError, EOFError):
            return {**m, "loai": "gói nén tar", "dau": "[không mở được gói]"}
    try:
        text = doc.doc(p).strip()
    except Exception as e:
        return {**m, "dau": f"[không đọc được: {type(e).__name__}]"}
    if text.startswith("[tệp nhị phân"):
        return {**m, "loai": f"{duoi}, nhị phân"}
    if duoi == "pdf":
        r = subprocess.run(["pdfinfo", p], capture_output=True, stdin=subprocess.DEVNULL).stdout.decode("utf-8", "replace")
        n = re.search(r"^Pages:\s*(\d+)", r, re.M)
        if not n:
            return {**m, "dau": "[không mở được PDF]"}
        m["trang"], m["dai"] = int(n[1]), f"{n[1]} trang"
        ghi = re.match(r"\[trang ([\d, ]*) là ảnh[^\n]*\]\n?", text)
        scan = len(ghi[1].split(",")) if ghi and ghi[1].strip() else 0
        text = re.sub(r"(?m)^-- trang \d+\n", "", text[ghi.end():] if ghi else text).strip()
        if scan or not text:
            m["loai"] = "pdf SCAN" if not text else f"pdf, {scan} trang SCAN"
        if not text:
            return m
    else:
        m["dai"] = f"{text.count(chr(10)) + 1} dòng" if text else "rỗng"
    m["dau"] = next((" ".join(d.split()) for d in text.splitlines() if d.strip()), "")[:60]
    if req["ta_hinh"] and duoi in ("pdf", "docx") and text:
        if duoi == "pdf":
            hinh = max(0, len(subprocess.run(["pdfimages", "-list", p], capture_output=True, stdin=subprocess.DEVNULL).stdout.splitlines()) - 2)
        else:
            with zipfile.ZipFile(p) as z:
                hinh = sum(n.startswith("word/media/") for n in z.namelist())
        if hinh:
            text += f"\n[DIỄN GIẢI] Bản gốc có {hinh} hình (con dấu, chữ ký, ảnh…) không nằm trong bản chữ này; cần thì xem bản gốc."
    m["luu"] = doc.luu_chu(p, text)
    m["chu"] = "doc_chu"
    if req["doan"]:  # chữ để tóm tắt; tệp dài chỉ gửi hai đầu
        k = req["doan"]
        m["doan"] = text if len(text) <= 2 * k else f"{text[:k]}\n[… bỏ {len(text) - 2 * k} ký tự ở giữa …]\n{text[-k:]}"
    return m

tep = sorted(
    os.path.join(r, n) for r, _, ns in os.walk("/app") if r != "/app/output" and not r.startswith("/app/output/") for n in ns if not n.startswith(".")
)
ra = {"tong": len(tep), "muc": []}
if len(tep) >= req["min_files"]:
    os.makedirs(doc.LUU, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        ra["muc"] = list(ex.map(muc, tep[:req["max_files"]]))
print(req["mark"] + json.dumps(ra, ensure_ascii=False))
""".strip()


def _cell(text: str) -> str:
    return " ".join(str(text).replace("|", "/").split()) or "-"


def text_path(entry: dict[str, Any]) -> str | None:
    """Đường dẫn bản chữ của tệp trong container; None nếu chưa có."""
    if entry["chu"] == "doc_text":
        return f"/tmp/doc_text/{entry['tep'].replace('/', '_')}.txt"
    return entry.get("luu") if entry["chu"] else None


class FileIndex:
    """Mục lục của một bài; bản trong container được ghi lại mỗi khi có thay đổi."""

    def __init__(self, entries: list[dict[str, Any]], total: int) -> None:
        self.entries = {e["tep"]: {**e, "doc": [], "thay": []} for e in entries}
        self.total = total
        self.questions: list[str] = []
        self.jobs: list[dict[str, Any]] = []  # các việc do bước chọn tệp tách ra (khao_sat.py)
        self.dirty = True
        self.table_path = "/tmp/chia_doc/bang_{run}.json"
        self.for_jobs = False  # mục lục cho agent chính tự chia việc (giao_viec.py)

    def render_jobs(self) -> str:
        """Bản gọn để chia việc: tóm tắt và đường dẫn bản chữ của từng tệp, quy định lên trước."""
        lines = [f"# Mục lục {self.total} tệp", "Tóm tắt chỉ để chia việc, không dùng làm số liệu.", "tệp | loại | độ dài | tóm tắt | bản chữ | kết quả đã có"]
        for e in sorted(self.entries.values(), key=lambda e: not e.get("quy_dinh")):
            lines.append(" | ".join([
                e["tep"], ("QUY ĐỊNH, " if e.get("quy_dinh") else "") + _cell(e["loai"]), _cell(e["dai"]), _cell(e.get("tom_tat") or e["dau"] or "CHƯA ĐỌC ĐƯỢC")[:300],
                (text_path(e) or "chưa có") + (" (thiếu trang)" if e.get("thieu_trang") else ""), _cell(" // ".join(e["thay"])),
            ]))
        if self.total > len(self.entries):
            lines.append(f"[còn {self.total - len(self.entries)} tệp chưa liệt kê: dùng find /app -type f]")
        return "\n".join(lines) + "\n"

    def render(self) -> str:
        if self.for_jobs:
            return self.render_jobs()
        lines = [HEAD.format(n=self.total)]
        lines += [f"Lần chia việc {i}: {_cell(q)[:200]}" for i, q in enumerate(self.questions, 1)]
        chosen = any("chon" in e for e in self.entries.values())
        if chosen:
            # Có tóm tắt thì thay cho dòng đầu; xếp theo nhóm để đọc từ quan trọng xuống.
            order = {"QUY_DINH": 0, "CAN_DOC": 1, "CHUA_RO": 2, "BO_QUA": 3}
            entries = sorted(self.entries.values(), key=lambda e: order.get(e.get("chon", ""), 1))
            lines.append("Tóm tắt chỉ để chọn tệp. Lý do xếp nhóm nằm trong ngoặc ở cột chọn.\ntệp | chọn | loại | độ dài | tóm tắt | bản chữ | đã đọc | tìm thấy")
        else:
            entries = list(self.entries.values())
            lines.append("tệp | loại | độ dài | dòng đầu | bản chữ | đã đọc | tìm thấy")
        for e in entries:
            about = [f"{e.get('chon')} ({_cell(e.get('ly_do', ''))[:80]})", _cell(e["loai"]), _cell(e["dai"]), _cell(e.get("tom_tat") or "CHƯA ĐỌC ĐƯỢC")[:300]]
            lines.append(" | ".join([
                e["tep"], *(about if chosen else [_cell(e[k]) for k in ("loai", "dai", "dau")]), e["chu"] or "chưa có", ", ".join(e["doc"]) or "chưa", _cell(" // ".join(e["thay"])),
            ]))
        if self.total > len(self.entries):
            lines.append(f"[còn {self.total - len(self.entries)} tệp chưa liệt kê: dùng find /app -type f]")
        return "\n".join(lines) + "\n"

    def _mark(self, entry: dict[str, Any], who: str) -> None:
        """Ghi ai đã đọc; mỗi công cụ một mục, bản mới thay bản cũ."""
        kept = [d for d in entry["doc"] if d.split(" ")[0] != who.split(" ")[0]]
        if [*kept, who] != entry["doc"] and who not in entry["doc"]:
            entry["doc"] = [*kept, who]
            self.dirty = True

    def add_table(self, run: int, question: str, table: list[dict[str, Any]]) -> None:
        """Điền kết quả của một lần chia_doc vào dòng của từng tệp."""
        self.questions.append(question)
        by_file: dict[str, list[dict[str, Any]]] = {}
        for row in table:
            by_file.setdefault(row["tep"], []).append(row)
        for path, rows in by_file.items():
            if (entry := self.entries.get(path)) is None:
                continue
            found = []
            for row in rows:
                if row.get("khong_co"):
                    found.append(f"không có ({row['trich']})" if row["trich"] else "không có")
                    continue
                skip = ("tep", "trich", "chua_ro", "trich_khong_khop", "tu_anh", "anh", "khop", "lech", "mot_luot", "phan_xu", "xet_ky")
                found.append(", ".join(f"{k}={v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in row.items() if k not in skip))
            flags = [name for key, name in (("khop", "KHỚP HAI LƯỢT"), ("phan_xu", "ĐÃ PHÂN XỬ"), ("xet_ky", "ĐÃ XÉT KỸ"), ("lech", "HAI LƯỢT ĐỌC LỆCH"), ("mot_luot", "MỚI ĐỌC MỘT LƯỢT"), ("tu_anh", "TỪ ẢNH, CHƯA KIỂM"), ("trich_khong_khop", "TRÍCH KHÔNG KHỚP"), ("chua_ro", "CHƯA RÕ")) if any(r.get(key) for r in rows)]
            text = "; ".join(found)
            if len(text) > SUMMARY_CHARS:
                text = f"{text[:SUMMARY_CHARS]}… ({len(rows)} dòng, xem {self.table_path.format(run=run)})"
            entry["thay"].append(f"[lần {run}] {text}" + (f" [{'; '.join(flags)}]" if flags else ""))
            self._mark(entry, "sub-agent")
        self.dirty = True

    def add_reads(self, output: Any) -> None:
        """Ghi nhận PDF đã đọc bằng read_document và ảnh vừa xem bằng view_image."""
        # Chỉ tính trang mà agent chính thật sự nhìn thấy trong kết quả, không tính bản chép lúc khảo sát.
        parts = re.split(r"(?m)^=== (/.*) ===$", output) if isinstance(output, str) and output.startswith("[read_document]") else []
        for path, body in zip(parts[1::2], parts[2::2]):
            if (entry := self.entries.get(path)) is not None:
                seen = entry.setdefault("da_xem", set())
                seen |= {int(p) for p, t in re.findall(r"(?m)^## Trang (\d+)\n(.*)", body) if t.strip() != "[chưa đọc được]"}
                total = entry.get("trang") or len(seen)
                if not seen:
                    continue
                self._mark(entry, "read_document" if len(seen) >= total else f"read_document {len(seen)}/{total} trang")
                if entry["chu"] != "doc_text":
                    entry["chu"], self.dirty = "doc_text", True
        if isinstance(output, list) and output and str(output[0].get("text", "")).startswith("Ảnh /"):
            path = output[0]["text"].split("\n", 1)[0][len("Ảnh "):]
            if (entry := self.entries.get(path)) is not None:
                self._mark(entry, "view_image")

    async def save(self, environment: BaseEnvironment, deadline: float) -> bool:
        """Ghi bản mới vào container nếu có thay đổi; lỗi thì để lần sau ghi lại."""
        if not self.dirty:
            return True
        fd, tmp_name = tempfile.mkstemp(prefix="vnpt_ml_")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(self.render())
            await asyncio.wait_for(environment.upload_file(tmp, PATH), timeout=max(0.1, min(UPLOAD_TIMEOUT_SEC, deadline - time.monotonic())))
        except asyncio.CancelledError:
            raise
        except Exception:
            return False
        finally:
            tmp.unlink(missing_ok=True)
        self.dirty = False
        return True


async def build(environment: BaseEnvironment, deadline: float, *, excerpt_chars: int = 0, min_files: int = MIN_FILES, describe: bool = False) -> FileIndex | None:
    """Lập mục lục và ghi vào container; None nếu ít tệp hoặc có lỗi."""
    payload = json.dumps({"mark": _DATA_MARK, "min_files": min_files, "max_files": MAX_FILES, "max_bytes": MAX_BYTES, "doan": excerpt_chars, "ta_hinh": describe})
    cmd = f"python3 - {shlex.quote(payload)} 2>/dev/null <<'__MUC_LUC_EOF__'\n{_SCRIPT}\n__MUC_LUC_EOF__"
    try:
        res = await environment.exec(f"bash -c {shlex.quote(cmd)}", timeout_sec=max(1, min(BUILD_TIMEOUT_SEC, int(deadline - time.monotonic()))))
        _, mark, raw = (res.stdout or "").rpartition(_DATA_MARK)
        data = json.loads(raw) if mark else {}
        if not data.get("muc"):
            return None
        index = FileIndex(data["muc"], data["tong"])
    except asyncio.CancelledError:
        raise
    except Exception:
        return None
    return index if await index.save(environment, deadline) else None
