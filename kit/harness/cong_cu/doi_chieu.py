#!/usr/bin/env python3
"""So việc phải làm với điều đã đổi thật trên phần mềm web: python3 doi_chieu.py TRƯỚC SAU GIÂY URL... < THAM_SỐ_JSON

TRƯỚC là thư mục dữ liệu thu_web.py tải lúc đầu bài; tải lại vào SAU rồi so từng tập. Tham số: {"bang_xet": tệp có `viec` và
`ket_luan`, "nop": [tệp kết quả]}. In một JSON: `doi` là các dòng đã đổi hoặc mới có, `chua` là việc chưa thấy dấu vết,
`lech` là tệp kết quả khác kết luận đã xét, `thieu` là phần lần này không tải lại được.
"""
import json
import os
import re
import subprocess
import sys
from collections import Counter

MA = re.compile(r"\b[A-Za-z]{1,8}[-/]?\d{2,}[\w-]*\b")
SO = "/tmp/trang/so_thao_tac.jsonl"
KQ = "KQ."


def doc_json(p, mac_dinh=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return mac_dinh


def cot_khoa(a, b):
    """Cột định danh: không trống, không trùng ở cả hai lần tải."""
    for c in (a or b)[0]:
        if all(c in r and r[c] not in ("", None) for r in a + b) and all(len({str(r[c]) for r in ds}) == len(ds) for ds in (a, b)):
            return c
    return None


def so_tap(a, b):
    """Các dòng khác nhau giữa hai lần tải một tập."""
    if not a and not b:
        return []
    if k := cot_khoa(a, b):
        cu = {str(r[k]): r for r in a}
        ra = []
        for r in b:
            t = cu.get(str(r[k]))
            if t is None:
                ra.append({"moi": r})
            elif khac := {c: [t.get(c), r.get(c)] for c in r if t.get(c) != r.get(c)}:
                ra.append({"muc": {c: r[c] for c in list(r)[:3] if c not in khac}, "doi": khac})
        moi = {str(r[k]) for r in b}
        return ra + [{"mat": r} for r in a if str(r[k]) not in moi]
    dem = Counter(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in a)
    ra = []
    for r in b:
        s = json.dumps(r, sort_keys=True, ensure_ascii=False)
        if dem[s]:
            dem[s] -= 1
        else:
            ra.append({"moi": r})
    return ra


def viec_chua_thay(viec, dau_vet):
    """Mỗi mã phải có ít nhất chừng ấy dấu vết như số việc nhắc tới nó: phiếu bị từ chối và thư báo từ chối là hai việc."""
    dau = [set(MA.findall(x)) for x in dau_vet]
    dem_viec, ra = Counter(), []
    for v in viec:
        ma = set(MA.findall(json.dumps(v, ensure_ascii=False)))
        if not ma:
            continue
        # Mã ít việc nhắc tới nhất là mã riêng của việc này.
        rieng = min(ma, key=lambda m: (sum(m in MA.findall(json.dumps(x, ensure_ascii=False)) for x in viec), -sum(m in d for d in dau), m))
        dem_viec[rieng] += 1
        if sum(rieng in d for d in dau) < dem_viec[rieng]:
            ra.append(v)
    return ra


def main():
    truoc, sau, giay, *url = sys.argv[1:]
    ts = json.load(sys.stdin)
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "thu_web.py"), sau, giay, *url], capture_output=True, text=True, timeout=float(giay) + 25)
    if r.returncode:
        raise SystemExit(r.stderr[-400:])
    thieu = json.loads(r.stdout.strip().splitlines()[-1])["thieu"]
    doi = {}
    for t in sorted(set(os.listdir(truoc)) | set(os.listdir(sau))):
        # Tập chỉ có ở một lần tải thường do lần kia tải hụt, không phải do thao tác.
        if t.endswith(".json") and (b := doc_json(os.path.join(sau, t))) and (ds := so_tap(doc_json(os.path.join(truoc, t), []), b)):
            doi[t[:-5]] = ds
    gui = []
    if os.path.exists(SO):
        with open(SO, encoding="utf-8") as f:
            gui = [x for x in f.read().splitlines() if x.strip()]
    bx = doc_json(ts.get("bang_xet") or "", {})
    viec = bx.get("viec") if isinstance(bx, dict) and isinstance(bx.get("viec"), list) else None
    dong = [json.dumps(x, ensure_ascii=False) for ds in doi.values() for x in ds]
    chua = []
    if viec:
        # Trang có thể không hiện thứ vừa gửi (thư đã gửi), khi đó tin vào sổ các lần gửi đã được nhận.
        theo_so = viec_chua_thay(viec, gui)
        chua = [v for v in viec_chua_thay(viec, dong) if v in theo_so]
    kl = bx.get("ket_luan") if isinstance(bx, dict) else None
    lech = []
    for p in ts.get("nop") or []:
        can = kl.get(p, kl) if isinstance(kl, dict) else kl
        if can and p.endswith(".json") and doc_json(p) != can:
            lech.append(p)
    print(KQ + json.dumps({"doi": doi, "gui": len(gui), "co_viec": bool(viec), "chua": chua, "lech": lech, "ket_luan": kl if lech else None, "thieu": thieu}, ensure_ascii=False))


if __name__ == "__main__":
    main()
