#!/usr/bin/env python3
"""Tải trọn dữ liệu của một phần mềm web về tệp JSON: python3 thu_web.py THƯ_MỤC GIÂY URL...

Chỉ GET. Đi theo liên kết trong trang: trang danh sách thì lấy đủ các trang nối tiếp, trang chi tiết (nhiều địa chỉ cùng dạng)
thì tải hết rồi ghép thành một tập, giữ cả phần chữ tự do. Trang dựng bằng JavaScript thì lấy qua API ghi trong mã của trang.
Tệp kèm được tải về và tách chữ. In ra một JSON: mô tả các tập và chữ của tệp kèm.

python3 thu_web.py --dinh THƯ_MỤC < TỆP_CHỮ: in các mục đã tải dính tới những mã có trong đoạn chữ đưa vào (đề, chứng từ), mã đứng
trước được ưu tiên. Nhờ hai việc này người làm không phải mở từng trang và không bỏ sót nguồn nào.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse as up
from collections import Counter

import trang as tr
from co_ban import doc_nhieu_trang, doc_trang

MAX_TRANG = 60
MAX_LOC = 25
MAX_CHI_TIET = 8000
MOT_DOT = 400
MAX_TEP = 40
# Tập nhỏ hơn chừng này ký tự thì in đủ mọi mục thay cho mô tả từng cột.
IN_HET = 6000
# Các mục dính tới mã đề nhắc: số bước lần theo, số mục mỗi tập, tổng ký tự.
BUOC_LAN, MAX_DINH, TRAN_DINH = 3, 25, 12000
NOI_DUNG, TEP_KEM = "Chữ trên trang", "Tệp đã tải"
DUOI_TEP = re.compile(r"(?i)\.(pdf|png|jpe?g|xlsx?|csv|docx?|xml|txt|zip)$")
# Trang mở ra để thao tác hoặc thoát phiên thì không đụng tới.
BO_QUA = re.compile(r"(?i)log-?out|sign-?out|dang-?xuat|thoat|xoa|delete|remove|(?:^|[/_-])huy(?:$|[/_-])|cancel|approve|/duyet|/gui(?:$|[/?])|reset|/(?:new|create|edit|them|sua|tao)(?:$|[/?])")
TIEN = re.compile(r"-?\d{1,3}(?:[.,]\d{3})*\s*(?:₫|đ|VND|VNĐ)")
NHOM_NGHIN = re.compile(r"-?\d{1,3}(?:([.,])\d{3}(?:\1\d{3})*)?")
MA = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[-/][A-Za-z0-9]+)*-?\d+[A-Za-z0-9]*\b")
SO = re.compile(r"-?(?:0|[1-9]\d{0,14})")
NGAY = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})((?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?)")


def la_tep(url):
    """Địa chỉ của một tệp: đuôi tệp nằm ở đường dẫn hoặc ở một tham số."""
    u = up.urlsplit(url)
    return any(DUOI_TEP.search(x) for x in (u.path, *(v for _, v in up.parse_qsl(u.query))))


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
    may = {up.urlsplit(u).netloc for u in url_dau}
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
            if s.scheme not in ("http", "https") or s.netloc not in may or BO_QUA.search(f"{s.path}?{s.query}") or v in da_thay or la_sang_trang(u, v, chu):
                continue
            if "*" in dang(v) and not la_tep(v):
                nhom.setdefault(dang(v), {}).setdefault(v, chu)
            elif la_tep(v):
                continue
            elif not s.query or so_loc < MAX_LOC:  # có tham số thì có thể là mục khác, cũng có thể chỉ là bộ lọc
                so_loc += bool(s.query) and v not in cho
                cho.append(v)

    tap = {}
    api = set()
    for u, t in trang:
        if not t["bang"] and not nhom and len(" ".join(t["chu"])) < 400:
            api |= tai_api(u, tap, thieu, het) if u.split("?")[0] not in api else set()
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
    co = {u for x in tap.values() for r in x["dong"] for u in (r.get(TEP_KEM) or "").split("; ")}
    return tap, thieu, [v for v in dict.fromkeys(v.split("#")[0] for _, t in trang for _, v in t["link"]) if la_tep(v) and v not in co]


def noi_cho_cut(r, chu, dai):
    """Danh sách hay cắt cụt cột chữ dài. Trang chi tiết có đoạn bắt đầu y như vậy mà dài hơn thì lấy cả đoạn.

    `dai`: độ dài lớn nhất của mỗi cột. Chỉ coi là bị cắt khi có dấu "…" hoặc giá trị dài kịch cột, kẻo tên công ty bị nối nhầm.
    """
    for c, v in r.items():
        if not isinstance(v, str) or len(v) < 10:
            continue
        goc = re.sub(r"\s*(?:…|\.\.\.)$", "", v)
        if goc == v and (len(v) < 60 or len(v) < dai[c] - 2):
            continue
        dau = " ".join(goc.split())
        for i in range(len(chu)):
            doan = [" ".join(" ".join(chu[i:k]).split()) for k in range(i + 1, len(chu) + 1)]
            if doan[-1].startswith(dau) and dau not in doan:  # hết đúng ở cuối dòng thì là đủ, không phải bị cắt
                r[c] = "\n".join(chu[i:])
                break


def ghep_chi_tiet(tap, d, ct):
    """Thêm chữ của trang chi tiết vào dòng cha, và gom bảng cùng tiêu đề của mọi trang thành một tập có cột mã cha."""
    ma = [chu for chu, _ in ct]
    cha = cot = None
    for ten, x in tap.items():
        for c in x["dong"][0]:
            co = {r[c] for r in x["dong"]}
            if len(co) == len(x["dong"]) and sum(m in co for m in ma) >= 0.95 * len(ma) and (cha is None or len(x["dong"]) < len(tap[cha]["dong"])):
                cha, cot = ten, c
    co_moi = Counter(x for _, t in ct for x in set(t["chu"]))
    nhan_rieng = tim_nhan([t["chu"] for _, t in ct])
    cap = [cap_chu(t["chu"], nhan_rieng) for _, t in ct]
    bang = [cac_bang(t) for _, t in ct]
    for c, (chu, t) in zip(cap, ct):
        # Lời thư, ghi chú: phần chữ không phải nhãn, không phải khung trang (dòng trang nào cũng có) và không chỉ nhắc lại mã.
        da = {x for k, v in c.items() for x in (k, v)}
        rieng = [x for x in t["chu"] if x not in da and (len(ct) <= 2 or co_moi[x] < 0.9 * len(ct)) and not all(re.fullmatch(r"[^:]{1,40}: .{1,200}", y) for y in re.split(r"\s+[·|•]\s+", x)) and not (chu and chu in x and len(x) < len(chu) + 25)]
        if rieng:
            c[NOI_DUNG] = "\n".join(rieng)
        if tep := [v.split("#")[0] for _, v in t["link"] if la_tep(v)]:
            c[TEP_KEM] = "; ".join(dict.fromkeys(tep))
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
        # Bỏ nhãn chỉ lặp lại mã của mục hoặc y hệt một cột đã có.
        cac = {r[cot]: r for r in tap[cha]["dong"]}
        lap = lambda k: all(k in c and (m in c[k] and len(c[k]) < len(m) + 15 or c[k] in cac.get(m, {}).values()) for m, c in theo_ma.items())
        them = [k for k in nhan if k not in tap[cha]["dong"][0] and not lap(k)]
        dai = {c: max(len(str(r.get(c) or "")) for r in tap[cha]["dong"]) for c in tap[cha]["dong"][0]}
        for r in tap[cha]["dong"]:
            noi_cho_cut(r, [x for x in theo_ma.get(r[cot], {}).get(NOI_DUNG, "").split("\n") if x], dai)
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


def phang(d, truoc=""):
    """Đối tượng JSON lồng nhau thành một dòng; danh sách đối tượng tách riêng: (dòng, {tên: danh sách})."""
    dong, con = {}, {}
    for k, v in d.items():
        if isinstance(v, dict):
            a, b = phang(v, f"{truoc}{k}.")
            dong.update(a)
            con.update(b)
        elif isinstance(v, list) and any(isinstance(x, dict) for x in v):
            con[truoc + k] = [x for x in v if isinstance(x, dict)]
        elif isinstance(v, list):
            dong[truoc + k] = "; ".join(map(str, v))
        else:
            dong[truoc + k] = v
    return dong, con


def deu_cot(dong):
    """Mọi dòng cùng bộ cột; JSON hay bỏ hẳn trường trống."""
    cot = list(dict.fromkeys(k for d in dong for k in d))
    return [{k: d.get(k) for k in cot} for d in dong]


def het_danh_sach(url, het):
    """Mọi mục của một danh sách API, đi tiếp theo `next...`; None nếu địa chỉ không trả danh sách. Kèm cờ đã đủ chưa và phần còn lại của câu trả lời."""
    ra, da, u = [], set(), url
    while u and u not in da:
        da.add(u)
        j = doc_trang(u)["json"]
        ds = j if isinstance(j, list) else next((v for v in j.values() if isinstance(v, list) and (not v or isinstance(v[0], dict)) and {"total", "count"} & {k.lower() for k in j}), None) if isinstance(j, dict) else None
        if ds is None:
            return None, True, j
        ra += [x for x in ds if isinstance(x, dict)]
        if not isinstance(j, dict) or not ds:
            return ra, True, None
        ke = next(((k, v) for k, v in j.items() if k.lower().startswith("next") and v not in (None, "", False)), None)
        tong = next((v for k, v in j.items() if k.lower() in ("total", "count") and isinstance(v, int)), None)
        if ke and isinstance(ke[1], str) and ke[1].startswith(("http", "/")):
            u = up.urljoin(url, ke[1])
        elif ke and len(ke[0]) > 4:
            ten = ke[0][4:].lstrip("_")
            u = f"{url}?{up.urlencode({ten[0].lower() + ten[1:]: ke[1]})}"
        else:
            return ra, tong is None or len(ra) >= tong, None
        if time.monotonic() > het:
            return ra, False, None
    return ra, True, None


def tai_api(url, tap, thieu, het):
    """Trang dựng bằng JavaScript: lấy mọi danh sách và chi tiết từng mục qua API ghi trong mã của trang. Trả về các địa chỉ đã đọc."""
    try:
        _, _, _, data = tr.tai(url)
        api = [dd for pt, dd in tr.tim_api(tr.ma_trang(url, tr.phan_tich(data))) if pt == "GET"]
    except Exception as e:
        thieu.append(f"{url}: không đọc được mã trang ({type(e).__name__})")
        return set()
    xong, goc = {url.split("?")[0]}, "{0.scheme}://{0.netloc}".format(up.urlsplit(url))
    mau_tep = next((dd for dd in api if re.search(r"(?i)(?:attach|file|tep|dinh-?kem|download)[^{]*\{[^}]*\}$", dd)), None)
    for dd in api:
        if "{" in dd or BO_QUA.search(dd):
            continue
        if time.monotonic() > het:
            thieu.append(f"chưa đọc API {dd}")
            continue
        try:
            ds, du, le = het_danh_sach(goc + dd, het)
        except (ValueError, OSError):  # chức năng không bật trong phần mềm này
            continue
        ten = re.sub(r"^(?:api|v\d+)_", "", re.sub(r"^(?:api|v\d+)_", "", ten_tap(dd)))
        if not du:
            thieu.append(f"API {dd}: mới lấy được {len(ds)} mục")
        con = {}
        if ds is None:  # một đối tượng, không phải danh sách: cấu hình, thông tin phiên
            if isinstance(le, dict):
                tap[f"cau_hinh_{ten}"] = {"dong": [{k: v if isinstance(v, (str, int, float, type(None))) else json.dumps(v, ensure_ascii=False) for k, v in le.items()}], "tu": goc + dd, "chu": []}
            xong.add(goc + dd)
            continue
        if ds and (ct := next((x for x in api if re.fullmatch(re.escape(dd) + r"/\{[^}]*\}", x)), None)):
            khoa = next(iter(ds[0]))
            if len(ds) <= MAX_CHI_TIET:
                try:
                    ds = [t["json"] if isinstance(t["json"], dict) else d for d, t in zip(ds, doc_nhieu_trang([f"{goc}{dd}/{up.quote(str(d[khoa]))}" for d in ds]))]
                except ValueError:  # mục không có trang chi tiết: danh sách đã là đủ
                    pass
        dong = []
        for d in ds:
            x, c = phang(d)
            if mau_tep and (tep := [f for v in x.values() if isinstance(v, str) for f in v.split("; ") if DUOI_TEP.search(f) and " " not in f]):
                x[TEP_KEM] = "; ".join(goc + re.sub(r"\{[^}]*\}", lambda _: up.quote(f), mau_tep) for f in tep)
            dong.append(x)
            ma = next(iter(x.items()), ("", ""))
            for k, v in c.items():
                # Cột mã cha mang tên tập cha, kẻo trùng với `id` của chính dòng con.
                con.setdefault(k, []).extend({f"{ten}.{ma[0]}": ma[1], **phang(y)[0]} for y in v)
        if dong:
            tap[ten] = {"dong": deu_cot(dong), "tu": goc + dd, "chu": []}
        for k, v in con.items():
            tap[f"{ten}_{re.sub(r'\W+', '_', k)}"] = {"dong": deu_cot(v), "tu": f"danh sách `{k}` trong từng mục của {goc}{dd}", "chu": []}
        xong.add(goc + dd)
    return xong


def tai_tep(tap, them, noi, thieu, het):
    """Tải mọi tệp kèm mà các tập nhắc tới, tách chữ nếu được. Cột TEP_KEM đổi từ địa chỉ thành đường dẫn đã lưu."""
    ra = {}
    # `them`: tệp có liên kết ngay ở trang danh sách, không rõ thuộc mục nào.
    for x in [*tap.values(), {"dong": [{"": "", TEP_KEM: "; ".join(them)}]}]:
        for r in x["dong"]:
            if not r.get(TEP_KEM):
                continue
            moi = []
            for u in r[TEP_KEM].split("; "):
                if u not in ra and (len(ra) >= MAX_TEP or time.monotonic() > het):
                    thieu.append(f"chưa tải tệp kèm {u}")
                elif u not in ra:
                    ra[u] = mot_tep(u, noi)
                    if ra[u] is None:
                        thieu.append(f"không tải được tệp kèm {u}")
                if ra.get(u) and next(iter(r.values())):
                    ra[u]["cua"].append(str(next(iter(r.values()))))
                moi.append(ra[u]["duong_dan"] if ra.get(u) else u)
            r[TEP_KEM] = "; ".join(moi)
    return [t for t in ra.values() if t and not t.get("co_san")]


def mot_tep(u, noi):
    """Tải một tệp kèm; tệp đã có sẵn trong /app thì dùng luôn, coi như không phải tệp kèm mới."""
    try:
        ma, _, _, data = tr.tai(u)
        if ma != 200:
            return None
        dd = os.path.join(noi, "tep", re.sub(r"[^\w.-]+", "_", next((v for _, v in up.parse_qsl(up.urlsplit(u).query) if DUOI_TEP.search(v)), up.unquote(up.urlsplit(u).path).rsplit("/", 1)[-1])).strip("_"))
        if os.path.exists(dd):  # hai địa chỉ khác nhau trùng tên tệp
            dd = re.sub(r"(\.\w+)$", lambda m: f"_{len(os.listdir(os.path.dirname(dd)))}{m[1]}", dd)
        os.makedirs(os.path.dirname(dd), exist_ok=True)
        for d, _, fs in os.walk("/app"):
            if os.path.basename(dd) in fs and open(co := os.path.join(d, os.path.basename(dd)), "rb").read() == data:
                return {"duong_dan": co, "chu": "", "cua": [], "co_san": True}
        with open(dd, "wb") as f:
            f.write(data)
    except Exception:
        return None
    chu = ""
    if dd.lower().endswith(".pdf"):
        chu = subprocess.run(["pdftotext", "-layout", dd, "-"], capture_output=True, timeout=20).stdout.decode("utf-8", "replace").strip()
    elif dd.lower().endswith((".txt", ".csv", ".xml")):
        chu = data.decode("utf-8", "replace")
    elif dd.lower().endswith((".xlsx", ".docx")):
        chu = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "doc.py"), dd], capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    return {"duong_dan": dd, "chu": chu if len(chu.strip()) > 20 else "", "cua": []}


def dinh_toi(tap, ma):
    """Mọi mục dính tới các mã `ma`: mục nhắc mã đó, rồi mục mà nó trỏ sang hoặc trỏ về nó. Trả về {tên tập: các dòng}."""
    # Khóa của mỗi tập là cột chữ đầu tiên không trùng.
    khoa = {}
    for t, x in tap.items():
        for c in x["dong"][0]:
            gt = [r[c] for r in x["dong"]]
            if all(isinstance(g, str) and re.search(r"\d", g) and len(g) <= 40 for g in gt) and len(set(gt)) == len(gt):
                khoa[t] = c
                break
    chu_so = {str(r[c]): (t, i) for t, c in khoa.items() for i, r in enumerate(tap[t]["dong"])}
    tu = lambda r: {m for v in r.values() if isinstance(v, str) for m in ([v] if v in chu_so else re.findall(r"[A-Za-z][\w]*(?:-[\w]+)+", v))}
    nhac = {}  # mã -> các dòng có nhắc
    for t, x in tap.items():
        for i, r in enumerate(x["dong"]):
            for m in tu(r):
                nhac.setdefault(m, []).append((t, i))
    lay, dem = {}, Counter()
    dau = [m for m in dict.fromkeys(ma) if m in nhac or m in chu_so]
    bien = [(m, True) for m in dau]
    da = set(dau)
    for _ in range(BUOC_LAN):
        moi = []
        for m, xuoi in bien:
            goc = [chu_so[m]] if m in chu_so else []
            # Mục được trỏ sang thì chỉ lấy thêm dòng con của chính nó; kéo mọi mục khác cùng trỏ tới nó thì lan ra cả kho dữ liệu.
            dong = goc + [x for x in nhac.get(m, []) if xuoi or (goc and x[0].startswith(goc[0][0] + "_"))]
            for t, i in dong:
                if (t, i) in lay or dem[t] >= MAX_DINH:
                    continue
                lay[t, i] = True
                dem[t] += 1
                r = tap[t]["dong"][i]
                for k in sorted(tu(r) - da):
                    if k in chu_so:
                        da.add(k)
                        moi.append((k, False))
        bien = moi
    ra = {}
    for t, i in lay:
        ra.setdefault(t, []).append(i)
    return dau, {t: [tap[t]["dong"][i] for i in sorted(ds)] for t, ds in ra.items()}


def in_dinh(tap, ma):
    dau, dinh = dinh_toi(tap, ma)
    if not dinh:
        return ""
    dong, dung = [], 0
    for t, ds in dinh.items():
        if len(json.dumps(tap[t]["dong"], ensure_ascii=False)) <= IN_HET:  # tập nhỏ đã được in trọn
            continue
        chu = f"Tập `{t}`:\n" + "\n".join(json.dumps({k: v for k, v in r.items() if v not in ("", None)}, ensure_ascii=False) for r in ds)
        if dung + len(chu) > TRAN_DINH:
            chu = f"Tập `{t}`: {len(ds)} mục dính tới, quá dài nên chưa in; lọc bằng script"
        dung += len(chu)
        dong.append(chu)
    return dong and f"Các mã đề hoặc tệp nhắc tới có trong phần mềm: {', '.join(dau[:40])}\n" + "\n".join(dong) or ""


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
        het = json.dumps(x["dong"], ensure_ascii=False)
        if len(het) <= IN_HET:
            dong += [f"- {c}: {g}" for c, g in x["kieu"].items()]
            dong += ["Đủ mọi mục:", *(json.dumps(r, ensure_ascii=False) for r in x["dong"])]
            ra[t] = "\n".join(dong)
            continue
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
            # Cột chữ gõ tay (ghi chú, trạng thái viết nhiều kiểu) thì phải thấy đủ mọi giá trị mới xếp nghĩa được.
            if len(khac) <= 12 or len(khac) <= 40 and len(gt) > 1.3 * len(khac) and not any(re.search(r"\d", str(g)) or len(str(g)) > 60 for g in khac):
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
        dong.append("Mẫu: " + json.dumps([{k: v[:300] if isinstance(v, str) else v for k, v in r.items()} for r in x["dong"][:2]], ensure_ascii=False))
        ra[t] = "\n".join(dong)
    return ra


def main():
    if sys.argv[1] == "--dinh":
        tap = {}
        for t in sorted(os.listdir(sys.argv[2])):
            if t.endswith(".json"):
                with open(os.path.join(sys.argv[2], t), encoding="utf-8") as f:
                    tap[t[:-5]] = {"dong": json.load(f)}
        print(in_dinh(tap, MA.findall(sys.stdin.read())))
        return
    noi, giay, url = sys.argv[1], float(sys.argv[2]), sys.argv[3:]
    het = time.monotonic() + giay
    tap, thieu, them = thu(url, het)
    os.makedirs(noi, exist_ok=True)
    tep = tai_tep(tap, them, noi, thieu, het + 10)
    for t, x in tap.items():
        x["kieu"] = doi_cot(x["dong"])
        with open(os.path.join(noi, t + ".json"), "w", encoding="utf-8") as f:
            json.dump(x["dong"], f, ensure_ascii=False)
    print(json.dumps({"tap": {t: {"so_muc": len(tap[t]["dong"]), "mo_ta": m} for t, m in mo_ta(tap).items()}, "tep": tep, "thieu": thieu}, ensure_ascii=False))


if __name__ == "__main__":
    main()
