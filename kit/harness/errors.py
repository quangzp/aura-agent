"""Nhận ra khi model thử đi thử lại mà vẫn gặp đúng một lỗi, dù mỗi lần gửi lệnh hơi khác."""
from __future__ import annotations

import html
import re
from collections import Counter, deque
from typing import Any

from .prompts import SAME_ERROR, SAME_ERROR_AGAIN, SAME_ERROR_SKIP

# Thử lại một lỗi 2-3 lần rồi tự thoát là bình thường: ở log b0002 và b0003, ngưỡng 3/5 nhắc thừa phần lớn.
MIN_HITS = 4
WINDOW = 6
# Để model kịp làm theo lời nhắc trước khi nhắc nữa.
QUIET_STEPS = 6
_SHORT_CHARS = 250
_PAGE_CHARS = 1500

_WORDS = re.compile(
    r"không (?:có|hợp lệ|tìm thấy|tồn tại|thể|được)|phải (?:là|có)|\blỗi\b|chưa đăng nhập|error|invalid|failed|exception|not found|denied|cannot", re.I
)
# Mã thoát 1 của các lệnh này nghĩa là không khớp hoặc có khác biệt; lỗi thật của chúng là 2.
_SEARCH = re.compile(r"\b(?:[zef]?grep|rg|diff|cmp)\b")
_SHELL = re.compile(r"exit_code: (-?\d+)\nstdout:\n(.*?)\n?stderr:\n(.*)", re.S)


def _last(text: str) -> str:
    return next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")


def _visible(text: str) -> list[str]:
    """Các dòng chữ nhìn thấy được; trang HTML thì bỏ hẳn CSS và JavaScript rồi mới bỏ thẻ."""
    if re.search(r"<html|<!doctype", text, re.I):
        # Thẻ có thể không đóng vì đầu ra bị `head` cắt.
        text = re.sub(r"<(style|script|title)\b.*?(?:</\1\s*>|\Z)", "\n", text, flags=re.S | re.I)
        text = html.unescape(re.sub(r"<[^>]*>", "\n", text))
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]


def find_error(output: Any, command: str = "") -> str | None:
    """Dòng lỗi chính trong kết quả công cụ, hoặc None nếu không có dấu hiệu lỗi rõ ràng."""
    if not isinstance(output, str):
        return None
    if output.startswith("Error ("):
        return output.split("\n", 1)[0]
    if (m := _SHELL.match(output)) is None:
        return None
    code, out, err = int(m[1]), m[2], m[3]
    both = f"{out}\n{err}"
    if found := re.search(r"^CHƯA GỬI: (.*)$", both, re.M):
        return found[1]
    if "Traceback" in both and (found := re.findall(r"^(\w[\w.]*(?:Error|Exception)\b.*)$", both, re.M)):
        return found[-1]
    if len(out) < 600 and (found := re.findall(r'^\s*\{\s*"(?:error|message)"\s*:\s*"([^"]+)"', out, re.M)):
        return found[-1]
    searching = _SEARCH.search(command) is not None
    if not searching:  # chữ do `grep` lọc ra là dữ liệu model đang tìm, không phải thông báo dành cho nó
        lines = _visible(out)
        size = len(" ".join(lines))
        if (status := re.findall(r"HTTP(?:/[\d.]+)? ([45]\d\d)", both)) and size < _PAGE_CHARS:
            detail = next((x for x in lines if _WORDS.search(x) and not x.startswith(("===", "HTTP"))), "")
            return f"HTTP {status[-1]} {detail}".strip()
        # Từ ngữ chỉ đáng tin khi đầu ra rất ngắn: trang dài có câu "Không có dòng nào" là bảng trống bình thường.
        if lines and size < _SHORT_CHARS and len(lines) <= (6 if "<" in out else 2) and (hits := [x for x in lines if _WORDS.search(x)]):
            return hits[-1]
    if code == 0:
        return None
    if searching and code == 1 and not re.search(r"^[\w./-]+: \S", err, re.M):
        return None
    return _last(err) or _last(out) or (f"mã thoát {code}" if code != 1 else None)


def signature(error: str) -> str:
    """Bỏ phần thay đổi giữa các lần thử (số, mã, giờ) để cùng một lỗi cho cùng một chuỗi."""
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{22}\b|\b0x[0-9a-f]+\b", "#", error, flags=re.I)
    text = re.sub(r"(?<!HTTP )(?<!\d)\d+(?:[.,:/-]\d+)*", "#", text)
    return re.sub(r"\s+", " ", text).strip().lower()[:160]


class ErrorTracker:
    """Đếm lỗi theo từng bước từ kết quả gốc, nên rút gọn hội thoại không làm sai số đếm."""

    def __init__(self) -> None:
        self._recent: deque[set[str]] = deque(maxlen=WINDOW)
        self._total: Counter[str] = Counter()
        self._reminded: Counter[str] = Counter()
        self._quiet = 0

    def add(self, results: list[tuple[str, Any]]) -> str | None:
        """Ghi nhận một bước gồm các cặp (tham số lệnh, kết quả gốc); trả về lời nhắc nếu đang kẹt."""
        errors = {signature(e): e for command, output in results if (e := find_error(output, command))}
        self._recent.append(set(errors))
        self._total.update(errors.keys())
        if self._quiet:
            self._quiet -= 1
            return None
        for sig, error in errors.items():
            if sum(sig in step for step in self._recent) < MIN_HITS or self._reminded[sig] >= 3:
                continue
            self._reminded[sig] += 1
            self._quiet = QUIET_STEPS
            text = (SAME_ERROR, SAME_ERROR_AGAIN, SAME_ERROR_SKIP)[self._reminded[sig] - 1]
            return text.format(error=re.sub(r"\s+", " ", error)[:120], count=self._total[sig])
        return None
