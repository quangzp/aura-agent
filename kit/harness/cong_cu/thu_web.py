#!/usr/bin/env python3
"""Tải trọn dữ liệu dạng bảng của một phần mềm web về tệp JSON: python3 thu_web.py THƯ_MỤC GIÂY URL...

Chỉ GET. Đi theo liên kết trong trang: trang danh sách thì lấy đủ các trang nối tiếp, trang chi tiết (nhiều địa chỉ cùng dạng)
thì tải hết rồi ghép thành một tập. In ra một JSON mô tả các tập, để người viết quy tắc biết có cột nào mà không phải mở trang.
"""
import json
import os
import re
import sys
import time
import urllib.parse as up
from collections import Counter

from co_ban import doc_nhieu_trang, doc_trang

MAX_TRANG = 60
MAX_LOC = 25
MAX_CHI_TIET = 8000
MOT_DOT = 400
# Trang mở ra để thao tác hoặc thoát phiên thì không đụng tới.
BO_QUA = re.compile(r"(?i)log-?out|sign-?out|dang-?xuat|thoat|xoa|delete|remove|(?:^|[/_-])huy(?:$|[/_-])|cancel|approve|/duyet|/gui(?:$|[/?])|reset|/(?:new|create|edit|them|sua|tao)(?:$|[/?])")
TIEN = re.compile(r"-?\d{1,3}(?:[.,]\d{3})*\s*(?:₫|đ|VND|VNĐ)")
NHOM_NGHIN = re.compile(r"-?\d{1,3}(?:([.,])\d{3}(?:\1\d{3})*)?")
SO = re.compile(r"-?(?:0|[1-9]\d{0,14})")
NGAY = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})((?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?)")


def dang(url):
    """Dạng của địa chỉ: khúc đường dẫn hoặc tham số có chữ số thành *. Hai đơn hàng khác nhau có cùng dạng."""
    u = up.urlsplit(url)
    sao = lambda k: "*" if re.search(r"\d", k) else k
    return "/".join(map(sao, u.path.split("/"))) + ("?" + "&".join(f"{k}={sao(v)}" for k, v in sorted(up.parse_qsl(u.query))) if u.query else "")


def ten_tap(url):
    u = up.urlsplit(url.replace("*", ""))
    return re.sub(r"\W+", "_", "_".join([u.path, *(v for _, v in sorted(up.parse_qsl(u.query)))])).strip("_") or "trang_chinh"


def la_sang_trang(u, v, chu):
    """Liên kết `v` trên trang `u` chỉ là số trang hoặc sắp xếp: doc_trang(het=True) đã lấy đủ các trang đó."""
    a, b = up.urlsplit(u), up.urlsplit(v)
    qa, qb = dict(up.parse_qsl(a.query)), dict(up.parse_qsl(b.query))
    khac = [k for k in {*qa, *qb} if qa.get(k) != qb.get(k)]
    return a.path == b.path and len(khac) == 1 and qb.get(khac[0], "1").isdigit() and not re.search(r"\d{4}|[^\W\d]-?\d", chu)


def tim_nhan(cac_chu):
    """Các dòng là nhãn đứng riêng, giá trị ở dòng dưới: trang nào cũng có dòng đó, còn dòng ngay sau thì đổi theo trang."""
    so, sau = Counter(), {}
    for chu in cac_chu:
        so.update(set(chu))
        for a, b in zip(chu, chu[1:]):
            sau.setdefault(a, set()).add(b)
    return {a for a, ds in sau.items() if len(cac_chu) > 2 and so[a] >= 0.9 * len(cac_chu) and len(ds) > 1 and len(a) <= 40 and not re.search(r"[:\[\]\d]", a)}


def cap_chu(chu, nhan=frozenset()):
    """Các cặp "Nhãn: giá trị" trong phần chữ của trang chi tiết; một dòng có thể có nhiều cặp ngăn bằng dấu ·."""
    ra = {a: "" if b in nhan else bo_ngoac(b) for a, b in zip(chu, chu[1:]) if a in nhan}
    for dong in chu:
        for x in re.split(r"\s+[·|•]\s+", dong):
            m = re.fullmatch(r"([^:]{1,40}): (.{1,200})", x.strip())
            if m and not re.search(r"\d", m[1]):
                ra.setdefault(m[1].strip(), bo_ngoac(m[2].strip()))
    return ra


def doi_cot(tap):
    """Đổi cả cột sang số hoặc ngày ISO khi MỌI giá trị cùng một dạng; không chắc thì để nguyên. Trả về ghi chú từng cột."""
    ghi = {}
    for c in list(tap[0]) if tap else []:
        gt = [d[c] for d in tap if isinstance(d.get(c), str) and d[c]]
        if not gt or any(not isinstance(d.get(c), str) for d in tap):
            continue
        if all(TIEN.fullmatch(g) for g in gt):
            doi, ghi[c] = (lambda s: int(re.sub(r"[^\d-]", "", s))), "tiền, đã đổi ra số nguyên"
        elif all(NHOM_NGHIN.fullmatch(g) for g in gt) and any(len(re.findall(r"[.,]", g)) > 1 for g in gt):  # 5,600,000: chắc chắn không phải số lẻ
            doi, ghi[c] = (lambda s: int(re.sub(r"[^\d-]", "", s))), "số nguyên, đã bỏ dấu ngăn nghìn"
        elif all(SO.fullmatch(g) for g in gt) and (len(set(gt)) < len(gt) or len(gt) == 1):  # không trùng nhau thì giống mã hơn là số lượng
            doi, ghi[c] = int, "số nguyên"
        elif all(NGAY.fullmatch(g) for g in gt) and all(int(NGAY.fullmatch(g)[2]) <= 12 for g in gt) and any(int(NGAY.fullmatch(g)[1]) > 12 for g in gt):
            def doi(s):
                m = NGAY.fullmatch(s)
                return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}" + m[4].replace("T", " ")
            ghi[c] = "ngày, đã đổi ra dạng YYYY-MM-DD"
        else:
            continue
        trong = "" if "ngày" in ghi[c] else None  # ngày trống vẫn là chữ để so sánh được
        for d in tap:
            d[c] = doi(d[c]) if d[c] else trong
    return ghi


def bo_ngoac(v):
    """Ô nhập liệu hiện là [giá trị]."""
    return v[1:-1].strip() if re.fullmatch(r"\[[^\[\]]*\]", v) else v


def cac_bang(t):
    """Các bảng có tiêu đề của một trang; bỏ dòng trống để nhập mới (chỉ có một ô có chữ trong bảng từ 4 cột)."""
    ra = []
    for b in t["bang"]:
        if b and isinstance(b[0], dict):
            b = [{k: bo_ngoac(v) for k, v in r.items()} for r in b]
            b = [r for r in b if len(r) < 4 or sum(map(bool, r.values())) > 1]
            if b:
                ra.append(b)
    return ra


def thu(url_dau, het):
    """(các tập {tên: {"dong", "tu", "chu"}}, các chỗ chưa lấy được)."""
    may = up.urlsplit(url_dau[0]).netloc
    cho, da_thay, trang, thieu = list(url_dau), set(), [], []
    so_loc = 0
    nhom = {}  # dạng -> {địa chỉ: chữ của liên kết}
    while cho:
        u = cho.pop(0).split("#")[0]
        if u in da_thay:
            continue
        if len(trang) >= MAX_TRANG or time.monotonic() > het:
            thieu.append(f"chưa mở {len(cho) + 1} trang, ví dụ {u}")
            break
        da_thay.add(u)
        try:
            t = doc_trang(u, het=True)
        except (ValueError, OSError) as e:
            thieu.append(str(e)[:200])
            continue
        if t["json"] is not None or t["tep"]:
            continue
        trang.append((u, t))
        for chu, v in t["link"]:
            v = v.split("#")[0]
            s = up.urlsplit(v)
            if s.scheme not in ("http", "https") or s.netloc != may or BO_QUA.search(f"{s.path}?{s.query}") or v in da_thay or la_sang_trang(u, v, chu):
                continue
            if "*" in dang(v):
                nhom.setdefault(dang(v), {}).setdefault(v, chu)
            elif not s.query or so_loc < MAX_LOC:  # có tham số thì có thể là mục khác, cũng có thể chỉ là bộ lọc
                so_loc += bool(s.query) and v not in cho
                cho.append(v)

    tap = {}
    for u, t in trang:
        bang = cac_bang(t)
        for i, b in enumerate(bang, 1):
            tap[ten_tap(u) + (f"_{i}" if len(bang) > 1 else "")] = {"dong": b, "tu": u, "chu": t["chu"][1:8]}

    bo_trung(tap)
    for d, dc in nhom.items():
        urls = [u for u in dc if u not in da_thay]
        if len(urls) > MAX_CHI_TIET:
            thieu.append(f"{len(urls)} trang dạng {d}: quá nhiều, chưa tải")
            continue
        ct = []
        for i in range(0, len(urls), MOT_DOT):
            if time.monotonic() > het:
                thieu.append(f"mới tải {i}/{len(urls)} trang dạng {d}")
                break
            try:
                ct += doc_nhieu_trang(urls[i:i + MOT_DOT])
            except ValueError as e:
                thieu.append(str(e)[:200])
                break
        if ct:
            ghep_chi_tiet(tap, d, [(dc[u], t) for u, t in zip(urls, ct)])
    bo_trung(tap)
    return tap, thieu


def ghep_chi_tiet(tap, d, ct):
    """Thêm chữ của trang chi tiết vào dòng cha, và gom bảng cùng tiêu đề của mọi trang thành một tập có cột mã cha."""
    ma = [chu for chu, _ in ct]
    cha = cot = None
    for ten, x in tap.items():
        for c in x["dong"][0]:
            co = {r[c] for r in x["dong"]}
            if len(co) == len(x["dong"]) and sum(m in co for m in ma) >= 0.95 * len(ma) and (cha is None or len(x["dong"]) < len(tap[cha]["dong"])):
                cha, cot = ten, c
    nhan_rieng = tim_nhan([t["chu"] for _, t in ct])
    cap = [cap_chu(t["chu"], nhan_rieng) for _, t in ct]
    bang = [cac_bang(t) for _, t in ct]
    dau = Counter(tuple(b[0]) for ds in bang for b in ds)
    for c, ds in zip(cap, bang):  # bảng dọc hai cột, "tiêu đề" mỗi trang một khác: thật ra là nhãn và giá trị
        for b in ds:
            if len(b[0]) == 2 and len(ct) > 2 and dau[tuple(b[0])] <= 2 and sum(k[0] == list(b[0])[0] for k in dau) > 2:
                k, v = b[0]
                c.update({k: v, **{x[k]: x[v] for x in b}})
                b.clear()
    nhan = [k for k in dict.fromkeys(k for c in cap for k in c)]
    goc = ten_tap(d) or "chi_tiet"
    if cha is None or len(set(ma)) != len(ma):
        cha, cot = None, "_trang"
        ma = [t["url"] for _, t in ct]
    theo_ma = dict(zip(ma, cap))
    if cha:
        them = [k for k in nhan if k not in tap[cha]["dong"][0]]
        for r in tap[cha]["dong"]:
            r.update({k: theo_ma.get(r[cot], {}).get(k, "") for k in them})
    elif nhan:
        tap[f"{goc}_trang"] = {"dong": [{cot: m, **{k: c.get(k, "") for k in nhan}} for m, c in theo_ma.items()], "tu": d, "chu": []}
    gom = {}
    for m, ds in zip(ma, bang):
        for b in ds:
            if b:
                gom.setdefault(tuple(b[0]), []).extend({cot if cot not in r else f"{cot} (trang)": m, **r} for r in b)
    for i, dong in enumerate(gom.values(), 1):
        tap[f"{goc}_chi_tiet_{i}"] = {"dong": dong, "tu": f"bảng trong từng trang {d}", "chu": []}


def bo_trung(tap):
    """Bỏ tập chỉ lặp lại dòng của tập khác (ví dụ phiếu hiện lại ở trang đơn), kẻo bị cộng hai lần."""
    for a in list(tap):
        for b in list(tap):
            if a == b or b not in tap:
                continue
            if "_chi_tiet_" not in a:  # cùng một danh sách, chỉ khác bộ lọc hoặc cách xếp
                if set(tap[a]["dong"][0]) == set(tap[b]["dong"][0]) and len(tap[a]["dong"]) <= len(tap[b]["dong"]):
                    ca, cb = (Counter(json.dumps(r, sort_keys=True) for r in tap[x]["dong"]) for x in (a, b))
                    if not ca - cb:
                        del tap[a]
                        break
                continue
            chung = [c for c in tap[a]["dong"][0] if c in tap[b]["dong"][0]]
            la = [c for c in tap[a]["dong"][0] if c not in chung]
            if len(la) > 1 or len(chung) < 2 or len(tap[a]["dong"]) > len(tap[b]["dong"]):
                continue
            co = {tuple(r[c] for c in chung) for r in tap[b]["dong"]}
            if len(co) == len(tap[b]["dong"]) and all(tuple(r[c] for c in chung) in co for r in tap[a]["dong"]):
                del tap[a]
                break


def mo_ta(tap):
    """Chữ mô tả từng tập: cột, kiểu, giá trị, liên hệ giữa các tập, vài dòng mẫu."""
    khoa = {(t, c): {r[c] for r in x["dong"]} for t, x in tap.items() for c in x["dong"][0] if len(x["dong"]) > 1 and len({str(r[c]) for r in x["dong"]}) == len(x["dong"])}
    ra = {}
    for t, x in tap.items():
        dong = [f"Tập `{t}`: {len(x['dong'])} mục, lấy từ {x['tu']}"]
        dong += [f"Chữ trên trang: {c}" for c in x["chu"] if len(c) > 30 and "[" not in c][:3]
        for c in x["dong"][0]:
            gt = [r[c] for r in x["dong"] if r[c] not in ("", None)]
            khac = list(dict.fromkeys(gt))
            s = f"- {c}"
            if ghi := x["kieu"].get(c):
                s += f" ({ghi})"
            if len(gt) < len(x["dong"]):
                s += f", {len(x['dong']) - len(gt)} mục trống ({'None' if gt and not isinstance(gt[0], str) else '\"\"'})"
            if (t, c) in khoa:
                s += ", không trùng"
            if len(khac) <= 12:
                s += ": các giá trị " + "; ".join(str(g)[:60] for g in khac)
            else:
                s += f": {len(khac)} giá trị"
                if all(isinstance(g, int) for g in gt) or all(re.match(r"\d{4}-\d\d-\d\d", str(g)) for g in gt):
                    s += f", từ {min(gt)} đến {max(gt)}"
                else:
                    s += ", ví dụ " + "; ".join(str(g)[:60] for g in khac[:3])
            noi = [f"{t2}.{c2}" for (t2, c2), co in khoa.items() if t2 != t and khac and isinstance(khac[0], str) and all(g in co for g in khac)]
            if noi:
                s += f" -> tra sang {noi[0]}"
            dong.append(s)
        dong.append("Mẫu: " + json.dumps(x["dong"][:2], ensure_ascii=False))
        ra[t] = "\n".join(dong)
    return ra


def main():
    noi, giay, url = sys.argv[1], float(sys.argv[2]), sys.argv[3:]
    tap, thieu = thu(url, time.monotonic() + giay)
    os.makedirs(noi, exist_ok=True)
    for t, x in tap.items():
        x["kieu"] = doi_cot(x["dong"])
        with open(os.path.join(noi, t + ".json"), "w", encoding="utf-8") as f:
            json.dump(x["dong"], f, ensure_ascii=False)
    print(json.dumps({"tap": {t: {"so_muc": len(tap[t]["dong"]), "mo_ta": m} for t, m in mo_ta(tap).items()}, "thieu": thieu}, ensure_ascii=False))


if __name__ == "__main__":
    main()
