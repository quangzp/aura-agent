#!/usr/bin/env python3
"""Chạy hai hàm quy tắc trên trọn dữ liệu rồi kiểm sổ: python3 ap_quy_tac.py QUY_TAC.py THƯ_MỤC_DỮ_LIỆU TỆP_KẾT_QUẢ...

`ghi_so(dl)` chỉ thấy dữ liệu gốc, `tra_so(so)` chỉ thấy sổ: kết quả không thể lọc thẳng trên dữ liệu gốc.
`tra_so` trả về {đường dẫn tệp: nội dung}, việc ghi tệp do code này làm.
Dòng bắt đầu bằng "CHƯA ĐẠT" là lỗi phải sửa.
"""
import ast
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
import unicodedata

import co_ban

HONG = "CHƯA ĐẠT: "
XEM = "XEM LẠI: "
# Có sẵn trong module, để quên một dòng import không tốn cả lượt viết lại.
CO_SAN = {
    "KHONG_DUNG": {},
    **{m.__name__: m for m in (collections, itertools, json, math, re)}, **{k: getattr(datetime, k) for k in ("date", "datetime", "timedelta")},
    **{k: getattr(collections, k) for k in ("Counter", "defaultdict")}, **{k: getattr(itertools, k) for k in ("combinations", "permutations", "product")},
    **{k: getattr(co_ban, k) for k in ("doi_ngay", "doi_thang", "doi_tien", "lam_tron")},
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


def gon(s):
    """Chữ thường, không dấu, chỉ còn chữ và số, có dấu cách hai đầu để so trọn từ."""
    s = "".join(c for c in unicodedata.normalize("NFD", str(s).lower().replace("đ", "d")) if not unicodedata.combining(c))
    return f" {re.sub(r'[\W_]+', ' ', s).strip()} "


def ve_sot(dl, script, quy_dinh):
    """Chỗ script nhiều khả năng bỏ quên, tìm bằng cách đối chiếu chữ của quy định, script và dữ liệu thật.

    Một: giá trị phân loại có trong dữ liệu, quy định có nhắc, mà script không đụng tới. Hai: script so bằng với một chữ không có ở đâu
    trong dữ liệu, nên điều kiện đó không bao giờ đúng.
    """
    try:
        cay = ast.parse(script)
    except SyntaxError:
        return []
    cha = {id(c): n for n in ast.walk(cay) for c in ast.iter_child_nodes(n)}
    so_bang, khac = set(), set()
    for n in ast.walk(cay):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.strip():
            c = cha.get(id(n))
            if isinstance(c, (ast.Tuple, ast.List, ast.Set)):
                c = cha.get(id(c))
            (so_bang if isinstance(c, ast.Compare) and all(isinstance(o, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) for o in c.ops) and not (n is c.left and isinstance(c.ops[0], (ast.In, ast.NotIn))) else khac).add(n.value)
    chu, luat, co, ra = [gon(c) for c in so_bang | khac if len(c) < 200], gon(quy_dinh), set(), []
    for t, muc in dl.items():
        for c in muc[0] if muc else ():
            g = collections.Counter(str(r[c]) for r in muc if r.get(c) not in (None, ""))
            co.update(g)
            if not 2 <= len(g) <= 12 or len(g) == len(muc) or any(re.search(r"\d", v) for v in g):
                continue
            for v, n in g.items():
                ten = gon(re.sub(r"\(.*?\)", "", v))
                if ten.strip() and ten in luat and not any(x.strip() and (x in gon(v) or ten in x) for x in chu):
                    ra.append(f"tập `{t}`, cột `{c}`: {n} mục có giá trị {v!r}, quy định có nhắc tới mà script không xét riêng")
    chuan_hoa = ".lower()" in script or "casefold" in script  # script tự hạ chữ thường rồi mới so thì chữ thường không phải là sai
    la = [s for s in so_bang - khac if len(s) > 2 and not (chuan_hoa and s == s.lower()) and s not in co and s not in dl and not any(s in r for m in dl.values() for r in m[:1])]
    # Chữ do chính script đặt ra (mã kết luận, tên nhóm) thì có ở chỗ khác trong script hoặc trong quy định viết y như vậy.
    ra += [f"script so bằng với {s!r} nhưng không mục nào trong dữ liệu có giá trị đúng như vậy; giá trị thật gần nhất: {[v for v in co if gon(s) in gon(v) or gon(v).strip() and gon(v) in gon(s)][:4]}" for s in sorted(la) if any(gon(s) in gon(v) or len(gon(v)) > 4 and gon(v) in gon(s) for v in co)]
    return ra[:12]


def doc_quy_dinh(thu_muc):
    """Quy định và đề do bên gọi để cạnh thư mục dữ liệu; không có thì thôi."""
    p = thu_muc.rstrip("/") + "_quy_dinh.txt"
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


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
        with open(sys.argv[1], encoding="utf-8") as f:
            script = f.read()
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
                for x in bi_loai(so, dl) + ve_sot(dl, script, doc_quy_dinh(sys.argv[2])) if not loi else []:
                    print(XEM + x)
    except Exception:
        loi = ["script lỗi:\n" + "\n".join(traceback.format_exc().strip().splitlines()[-6:])]
    for x in loi:
        print(HONG + x)


if __name__ == "__main__":
    main()
