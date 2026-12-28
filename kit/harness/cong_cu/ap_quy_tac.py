#!/usr/bin/env python3
"""Chạy hai hàm quy tắc trên trọn dữ liệu rồi kiểm sổ: python3 ap_quy_tac.py QUY_TAC.py THƯ_MỤC_DỮ_LIỆU TỆP_KẾT_QUẢ...

`ghi_so(dl)` chỉ thấy dữ liệu gốc, `tra_so(so)` chỉ thấy sổ: kết quả không thể lọc thẳng trên dữ liệu gốc.
`tra_so` trả về {đường dẫn tệp: nội dung}, việc ghi tệp do code này làm.
Dòng bắt đầu bằng "CHƯA ĐẠT" là lỗi phải sửa.
"""
import collections
import copy
import datetime
import glob
import itertools
import json
import math
import os
import re
import runpy
import sys
import traceback

import co_ban

HONG = "CHƯA ĐẠT: "
XEM = "XEM LẠI: "
# Có sẵn trong module, để quên một dòng import không tốn cả lượt viết lại.
CO_SAN = {
    "KHONG_DUNG": {},
    **{m.__name__: m for m in (collections, itertools, json, math, re)}, **{k: getattr(datetime, k) for k in ("date", "datetime", "timedelta")},
    **{k: getattr(collections, k) for k in ("Counter", "defaultdict")}, **{k: getattr(itertools, k) for k in ("combinations", "permutations", "product")},
    **{k: getattr(co_ban, k) for k in ("doi_ngay", "doi_tien", "lam_tron")},
}


def tap_cha(dl):
    """Tập mà mã của nó được tập khác nhắc tới (đơn hàng của dòng hàng): thường chỉ để tra cứu nên không bắt có dòng sổ."""
    ra = set()
    for a, x in dl.items():
        # Chỉ xét cột đầu: phiếu hoàn cũng có cột mã đơn không trùng nhau, nhưng nó không phải tập cha của đơn.
        c = next(iter(x[0]))
        khoa = {r.get(c) for r in x if isinstance(r.get(c), str)}
        if len(x) < 2 or len(khoa) != len(x):
            continue
        for b, y in dl.items():
            if a != b and any(isinstance(y[0][k], str) and len({r.get(k) for r in y}) > 1 and all(r.get(k) in khoa for r in y) for k in y[0]):
                ra.add(a)
    return ra


def kiem(so, dl, khong_dung):
    """Các lỗi của sổ. Không xét đúng sai của quy tắc, chỉ xét có bỏ sót tập hoặc ghi không đúng dạng."""
    if not isinstance(so, list) or not so or not all(isinstance(d, dict) for d in so):
        return ["`ghi_so` phải trả về một list các dict, không rỗng"]
    loi = []
    la = {str(d.get("tap")) for d in so} - set(dl)
    if la:
        loi.append(f"dòng sổ có `tap` không phải tên tập dữ liệu: {sorted(la)[:5]}")
    long = {c for d in so for c, v in d.items() if isinstance(v, (list, dict, set, tuple))}
    if long:
        loi.append(f"cột {sorted(long)} của sổ chứa danh sách; mỗi mục trong đó phải là một dòng sổ riêng, có kỳ của riêng nó")
    co, cha = {d.get("tap") for d in so}, tap_cha(dl)
    for t in dl:
        if t not in co and t not in cha and not str(khong_dung.get(t) or "").strip():
            loi.append(f"tập `{t}` ({len(dl[t])} mục) không có dòng sổ nào. Mục của tập này có góp vào kết quả thì ghi mỗi mục một dòng với `tap` là tên tập; thật sự không dùng thì khai ở biến KHONG_DUNG đầu module")
    return loi


def bi_loai(so, dl):
    """Nhóm mục (cùng một giá trị ở cột phân loại) không có mục nào vào sổ: quy định chỉ loại ở một loại kết quả hay bị áp nhầm cho mọi kết quả."""
    ra = []
    for t, muc in dl.items():
        khoa = next((c for c in muc[0] if isinstance(muc[0][c], str) and len({str(r.get(c)) for r in muc}) == len(muc)), None) if len(muc) > 1 else None
        if khoa is None:
            continue
        co = {str(v) for d in so if d.get("tap") == t for v in d.values()}
        vao = [str(r[khoa]) in co for r in muc]
        if not any(vao):
            continue
        for c in muc[0]:
            nhom = {}
            for r, v in zip(muc, vao):
                if isinstance(r.get(c), str) and r[c]:
                    nhom.setdefault(r[c], []).append(v)
            if 2 <= len(nhom) <= 8 and len(muc) > 2 * len(nhom):
                ra += [f"tập `{t}`: cả {len(v)} mục có `{c}` = {g!r} đều không vào sổ" for g, v in nhom.items() if not any(v)]
    return ra[:12]


def ghi(ra, tep):
    """Ghi các tệp kết quả từ giá trị `tra_so` trả về. Trả về lỗi nếu không rõ nội dung nào của tệp nào."""
    if not isinstance(ra, dict) or not ra:
        return ["`tra_so` phải trả về dict {đường dẫn tệp: nội dung}"]
    if not any(p in ra for p in tep):
        if len(tep) > 1:
            return [f"`tra_so` phải trả về dict có khóa là các đường dẫn {tep}"]
        ra = {tep[0]: ra}
    loi = []
    for p in tep:
        if p not in ra:
            loi.append(f"`tra_so` chưa trả về nội dung của {p}")
            continue
        x = ra[p]
        print(f"{p}: {json.dumps(x, ensure_ascii=False, default=str)[:6000]}")
        if p.lower().endswith((".csv", ".xlsx")):
            if not isinstance(x, list) or not x or not all(isinstance(d, dict) for d in x):
                loi.append(f"nội dung của {p} phải là list dict, khóa là tên cột")
                continue
            (co_ban.ghi_csv if p.lower().endswith(".csv") else co_ban.ghi_xlsx)(p, x, cot=list(x[0]))
        elif isinstance(x, str) and not p.lower().endswith(".json"):
            with open(p, "w", encoding="utf-8") as f:
                f.write(x)
        else:
            co_ban.ghi_json(p, x)
    return loi


def in_so(so, dl):
    for t in dl:
        dong = [d for d in so if d.get("tap") == t]
        if dong:
            print(f"- {t}: {len(dl[t])} mục, {len(dong)} dòng sổ. Mẫu: {json.dumps(dong[0], ensure_ascii=False, default=str)[:400]}")


def main():
    dl = {os.path.basename(p)[:-5]: json.load(open(p, encoding="utf-8")) for p in sorted(glob.glob(os.path.join(sys.argv[2], "*.json")))}
    try:
        m = runpy.run_path(sys.argv[1], init_globals=CO_SAN, run_name="quy_tac")
        so = m["ghi_so"](copy.deepcopy(dl))
        khong_dung = m.get("KHONG_DUNG") or {}
        loi = kiem(so, dl, khong_dung)
        if not (loi and loi[0].startswith("`ghi_so`")):
            print("Sổ:")
            in_so(so, dl)
            for t, ly_do in khong_dung.items():
                print(f"- không ghi sổ {t}: {ly_do}")
            if not loi:
                print("Tra sổ:")
                loi += ghi(m["tra_so"](so), sys.argv[3:])
                for x in bi_loai(so, dl) if not loi else []:
                    print(XEM + x)
    except Exception:
        loi = ["script lỗi:\n" + "\n".join(traceback.format_exc().strip().splitlines()[-6:])]
    for x in loi:
        print(HONG + x)


if __name__ == "__main__":
    main()
