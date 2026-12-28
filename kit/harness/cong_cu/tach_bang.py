#!/usr/bin/env python3
"""Đổi mọi bảng trong tệp Excel, CSV thành tập JSON cùng dạng với dữ liệu tải từ web: python3 tach_bang.py THƯ_MỤC_RA GỐC...

Bảng không rõ dòng tiêu đề hoặc CSV không phải UTF-8 thì không đổi, vì đoán sai hại hơn là để người làm tự mở. In ra JSON mô tả.
"""
import datetime as dt
import json
import os
import re
import sys

import co_ban
import quet
import thu_web


def gon(v):
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d" if v.time() == dt.time() else "%Y-%m-%d %H:%M:%S")
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    return "" if v is None else v


def cac_tap(p):
    """{tên tập: (các dòng, ghi chú)} của một tệp."""
    ra = {}
    goc = re.sub(r"\W+", "_", os.path.basename(p).rsplit(".", 1)[0]).strip("_")
    la_csv = not p.lower().endswith((".xlsx", ".xlsm"))
    bang = quet.bang_csv(p) if la_csv else quet.bang_xlsx(p)
    for i, b in enumerate(bang, 1):
        if not b["dong_tieu_de"] or not b["so_dong"] or any("UTF-8" in x for x in b.get("canh_bao", [])):
            continue
        if la_csv:
            if b["dong_tieu_de"] != 1:
                continue
            with open(p, encoding="utf-8-sig") as f:
                dau = f.readline()
            dong = co_ban.doc_csv(p, ngan=max(",;\t|", key=dau.count))
        else:
            import openpyxl

            a, z = re.fullmatch(r"cột (\w+)-(\w+)", b["vung"]).groups()
            wb = openpyxl.load_workbook(p)
            dong = co_ban.doc_xlsx(p, b["ten"], f"{a}{b['dong_tieu_de']}:{z}{wb[b['ten']].max_row}")
        dong = [{k: gon(v) for k, v in d.items() if k != "_tep" and (k != "_loi" or v) and k != "_dong"} for d in dong]
        dong = thu_web.deu_cot([d for d in dong if any(v != "" for v in d.values())])
        if dong:
            ten = goc + (f"_{re.sub(r'\W+', '_', b['ten'])}" if b["ten"] and len(bang) > 1 else "") + (f"_{i}" if sum(x["ten"] == b["ten"] for x in bang) > 1 else "")
            ra[ten] = (dong, [f"Chữ phía trên bảng: {x}" for x in b["phia_tren"]] + [f"CHÚ Ý: {x}" for x in b.get("canh_bao", [])])
    return ra


def main():
    noi, tap, ghi_chu = sys.argv[1], {}, {}
    os.makedirs(noi, exist_ok=True)
    for goc in sys.argv[2:]:
        for d, _, fs in sorted(os.walk(goc)):
            if d.startswith("/app/output"):
                continue
            for f in sorted(fs):
                p = os.path.join(d, f)
                if not f.lower().endswith((".xlsx", ".xlsm", ".csv", ".tsv")):
                    continue
                try:
                    moi = cac_tap(p)
                except Exception as e:
                    print(f"{p}: {type(e).__name__}: {e}", file=sys.stderr)
                    continue
                for t, (dong, chu) in moi.items():
                    if os.path.exists(os.path.join(noi, t + ".json")) or t in tap:
                        t += "_tep"
                    tap[t], ghi_chu[t] = {"dong": dong, "tu": p, "chu": []}, chu
    for t, x in tap.items():
        x["kieu"] = thu_web.doi_cot(x["dong"])
        with open(os.path.join(noi, t + ".json"), "w", encoding="utf-8") as f:
            json.dump(x["dong"], f, ensure_ascii=False)
    print(json.dumps({t: {"tep": tap[t]["tu"], "so_muc": len(tap[t]["dong"]), "mo_ta": "\n".join([m, *ghi_chu[t]])} for t, m in thu_web.mo_ta(tap).items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
