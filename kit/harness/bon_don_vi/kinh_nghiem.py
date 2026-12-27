"""Lưu ý làm việc đóng sẵn cho từng đơn vị, đọc từ kinh_nghiem.json. Lúc chấm chỉ đọc, không học thêm.

Mỗi lưu ý: {"luu_y": "...", "khi": ["từ khóa"]}. `khi` rỗng hoặc không có thì luôn đưa vào; có thì chỉ đưa
khi ngữ cảnh của bước chứa ít nhất một từ khóa. Chỉ ghi cách làm: thể lệ cấm ghi sẵn đáp án, tên, mã, số liệu của bài.
Mục đứng trước được ưu tiên khi hết chỗ. Đặt AURA_KINH_NGHIEM=0 để tắt khi cần so sánh.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

DON_VI = ("plan", "memory", "suy_luan", "thuc_thi")
# Chỗ chừa sẵn trong mỗi lượt gọi của một đơn vị. Dữ liệu không được lấn vào, nên thêm lưu ý sau này không đẩy dữ liệu ra.
TRAN_LUU_Y = 600
KY_TU_MOI_TOKEN = 2.4
TIEU_DE = "## Lưu ý từ kinh nghiệm (chỉ là gợi ý; đề bài và quy định của bài luôn được ưu tiên)"
_TEP = Path(__file__).resolve().parent / "kinh_nghiem.json"


def doc(tep: Path = _TEP) -> dict[str, list[dict]]:
    """Đọc và kiểm kho; sai mẫu thì báo lỗi ngay để test bắt được trước khi đóng gói."""
    kho = json.loads(tep.read_text(encoding="utf-8"))
    if la := set(kho) - set(DON_VI):
        raise ValueError(f"đơn vị lạ trong {tep.name}: {', '.join(sorted(la))}")
    for don_vi, ds in kho.items():
        for x in ds:
            khi = x.get("khi", []) if isinstance(x, dict) else None
            if not isinstance(khi, list) or not all(isinstance(k, str) for k in khi) or not str(x.get("luu_y") or "").strip():
                raise ValueError(f"lưu ý sai mẫu ở '{don_vi}': {x}")
    return kho


def lay(don_vi: str, ngu_canh: str = "", *, kho: dict[str, list[dict]] | None = None) -> str:
    """Đoạn lưu ý để nối vào lời nhắc của đơn vị, hoặc chuỗi rỗng. Không bao giờ vượt TRAN_LUU_Y."""
    if don_vi not in DON_VI:
        raise ValueError(f"không có đơn vị '{don_vi}'")
    if os.environ.get("AURA_KINH_NGHIEM") == "0":
        return ""
    if kho is None:
        try:
            kho = doc()
        except (OSError, ValueError):
            return ""  # kho hỏng thì mất gợi ý, không được làm hỏng bài
    thuong = ngu_canh.lower()
    dong = [TIEU_DE]
    for x in kho.get(don_vi, []):
        khi = x.get("khi") or []
        if khi and not any(k.lower() in thuong for k in khi):
            continue
        them = f"- {' '.join(x['luu_y'].split())}"
        if math.ceil(len("\n".join([*dong, them])) / KY_TU_MOI_TOKEN) <= TRAN_LUU_Y:
            dong.append(them)
    return "\n".join(dong) if len(dong) > 1 else ""
