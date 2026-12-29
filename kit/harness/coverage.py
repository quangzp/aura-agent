"""Bài nhiều tệp: code ghi lại tệp đầu vào nào đã được mở; trước lúc finish nhắc một lần những tệp chưa mở.

Không gắn với loại bài: chỉ dựa vào danh sách tệp trong /app và các lệnh model đã gọi.
"""
from __future__ import annotations

import os
import posixpath
import re
from collections import defaultdict

MIN_FILES = int(os.environ.get("HARNESS_COVERAGE_MIN_FILES") or 15)
# Còn ít hơn chừng này giây thì không chặn finish nữa (đọc thêm theo thư mục cần 2-4 bước, khoảng 15-60s).
MIN_LEFT_SEC = float(os.environ.get("HARNESS_COVERAGE_MIN_LEFT") or 150)
ENABLED = os.environ.get("HARNESS_COVERAGE") != "0"

IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")
_SKIP_DIRS = ("/app/output/", "/app/.", "/app/__")
# Lệnh shell đọc nội dung cả thư mục (khác ls/find chỉ liệt kê tên).
_READS_DIR = re.compile(r"doc\.py|zcat|zgrep|\bcat\b|grep\s+-\w*r|\bglob\b|os\.walk|listdir|iterdir|rglob|scandir|\bfor\s+\w+\s+in\b|xargs|-exec\b")
_LIST_MAX = 30


def input_files(files: list[str]) -> list[str]:
    """Tệp đầu vào thật: bỏ tệp ẩn (cookie, token), thư mục kết quả và tệp cài sẵn của harness."""
    out = []
    for f in files:
        if not f.startswith("/app/") or any(f.startswith(d) for d in _SKIP_DIRS):
            continue
        if any(part.startswith(".") for part in f.split("/")[2:]):
            continue
        out.append(f)
    return out


class Coverage:
    def __init__(self, files: list[str]):
        self.files = sorted(set(files))
        self.seen: set[str] = set()
        self.checked = False
        self._dirs = {f: [d for d in _ancestors(f)] for f in self.files}

    @property
    def active(self) -> bool:
        return ENABLED and len(self.files) >= MIN_FILES

    def record(self, name: str, raw_args: str) -> None:
        """Đánh dấu tệp đã mở theo lệnh vừa chạy (tên tệp xuất hiện, hoặc cả thư mục được đọc)."""
        if not raw_args or name in ("note", "finish", "screen"):
            return
        text = raw_args.replace("\\/", "/")
        reads_dir = name == "read_document" or (name == "shell" and _READS_DIR.search(text) is not None)
        for f in self.files:
            if f in self.seen:
                continue
            base = posixpath.basename(f)
            if base in text:
                self.seen.add(f)
                continue
            if not reads_dir:
                continue
            ext = posixpath.splitext(f)[1].lower()
            if ext in IMAGES:
                continue  # ảnh phải xem từng tấm
            if name == "read_document" and ext != ".pdf":
                continue
            if any(_mentions_dir(text, d) for d in self._dirs[f]):
                self.seen.add(f)

    def unseen(self) -> list[str]:
        return [f for f in self.files if f not in self.seen]

    def message(self, missing: list[str]) -> str:
        groups: dict[str, list[str]] = defaultdict(list)
        for f in missing:
            groups[posixpath.dirname(f)].append(posixpath.basename(f))
        lines = []
        shown = 0
        for d, names in sorted(groups.items()):
            if shown >= _LIST_MAX:
                lines.append(f"- … và {sum(len(v) for v in groups.values()) - shown} tệp khác")
                break
            take = names[: _LIST_MAX - shown]
            shown += len(take)
            more = f" (+{len(names) - len(take)} tệp)" if len(names) > len(take) else ""
            lines.append(f"- {d}/: {', '.join(take)}{more}")
        kinds = {posixpath.splitext(f)[1].lower() for f in missing}
        how = []
        if ".pdf" in kinds:
            how.append("PDF (kể cả scan): `read_document` với đường dẫn THƯ MỤC, đọc cả loạt một lần")
        if kinds - {".pdf"} - set(IMAGES):
            how.append("tệp chữ, bảng tính, nén: `python3 /tmp/cong_cu/doc.py THƯ_MỤC` một lần")
        if kinds & set(IMAGES):
            how.append("ảnh: `view_image` từng tấm")
        return (
            f"Chưa kết thúc: còn {len(missing)}/{len(self.files)} tệp đầu vào chưa mở lần nào:\n"
            + "\n".join(lines)
            + "\nĐọc theo thư mục, không mở từng tệp: "
            + "; ".join(how)
            + ". Nội dung nào làm đổi kết quả (quy định, phiếu điều chỉnh, dữ liệu bổ sung) thì sửa lại tệp kết quả. "
            "Tệp nào xem tên/nội dung đã rõ là không liên quan thì bỏ qua. Xong thì gọi finish lại."
        )


def _ancestors(f: str) -> list[str]:
    out = []
    d = posixpath.dirname(f)
    while d not in ("/app", "/", ""):
        out.append(d)
        d = posixpath.dirname(d)
    return out


def _mentions_dir(text: str, d: str) -> bool:
    i = text.find(d)
    while i != -1:
        end = i + len(d)
        nxt = text[end] if end < len(text) else ""
        # /app/files khớp "/app/files", "/app/files/", "/app/files/*" nhưng không khớp "/app/files2".
        if nxt in ("", "/", "'", '"', " ", "*", "\\", ")", "]", ",", ";", "\n"):
            if nxt != "/" or text[end + 1 : end + 2] in ("", "*", "'", '"', " ", "\\", ")", "]", ",", ";", "\n"):
                return True
        i = text.find(d, i + 1)
    return False
