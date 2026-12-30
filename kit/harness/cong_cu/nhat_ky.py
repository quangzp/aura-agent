"""Chạy trong container lúc dựng memory: đọc mọi tệp nhật ký thành một bảng CSV, để đơn vị thực thi khỏi tự tách dòng.

Hiểu dòng JSON, khóa=giá trị và "giờ MỨC dịch_vụ nội dung"; một tệp lẫn nhiều kiểu, cả .gz cũng được.
Chỉ tách dữ liệu và đổi giờ, không áp quy định nào. Dòng không hiểu thì trả về nguyên văn, không bỏ lặng.
"""
import csv
import datetime as dt
import gzip
import json
import re
from collections import Counter

from co_ban import doi_ngay

COT = ["gio_vn", "mui_goc", "muc", "dich_vu", "ma_loi", "noi_dung", "dong_phu", "khac", "tep", "dong"]
# Quá mức này thì tệp để nguyên cho agent đọc.
MAX_BYTE = 30_000_000
MAX_LA = 10
_TEN_LOG = re.compile(r"\.log\b|/logs?/", re.I)
_MUC = "TRACE|DEBUG|INFO|INFORMATION|NOTICE|WARN|WARNING|ERROR|ERR|SEVERE|CRITICAL|CRIT|FATAL|ALERT|EMERG"
_NGAY_LOG = r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}"
_LUC = re.compile(rf"({_NGAY_LOG})(?:T|\s+)(\d{{1,2}}):(\d\d)(?::(\d\d)(?:[.,](\d{{1,9}}))?)?\s*(Z|UTC|GMT|[+-]\d\d(?::?\d\d)?)?(?![\w:])", re.A)
_DONG_LOG = re.compile(rf"[\s|-]*(?:\[?({_MUC})\]?:?[\s|-]+\[?([\w./-]*\w)\]?|\[?([\w./-]*\w)\]?:?[\s|-]+\[?({_MUC})\]?)(?=[\s:|-]|$)[\s:|-]*(.*)", re.S)
_KHOA_LOG = {"gio": ("timestamp", "@timestamp", "ts", "time", "datetime"), "mui": ("tz", "timezone"), "muc": ("severity", "level", "lvl", "log_level"),
             "dich_vu": ("service", "svc", "app", "component", "logger"), "ma_loi": ("err_code", "error_code", "err", "code"), "chu": ("detail", "message", "msg")}


def _lech_mui(x):
    x = str(x).strip()
    if x.upper() in ("Z", "UTC", "GMT"):
        return dt.timedelta(0)
    if m := re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d\d))?", x, re.A | re.I):
        return (1 if m[1] == "+" else -1) * dt.timedelta(hours=int(m[2]), minutes=int(m[3] or 0))
    raise ValueError(f"múi giờ không rõ: {x!r}")


def _luc_log(m, mui):
    """(giờ Việt Nam, múi giờ ghi trong log). Log không ghi múi giờ thì giữ nguyên giờ, múi là ""."""
    mui = str(mui or m[6] or "")
    luc = dt.datetime.combine(doi_ngay(m[1], "dmy"), dt.time(int(m[2]), int(m[3]), int(m[4] or 0), int((m[5] or "0")[:6].ljust(6, "0"))))
    return (luc - _lech_mui(mui) + dt.timedelta(hours=7) if mui else luc), mui


def _tach_dong(dong):
    """Một bản ghi từ một dòng nhật ký; không hiểu thì ValueError."""
    o = None
    if dong.startswith("{"):
        o = json.loads(dong)
    elif re.match(r"[\w@.]+=", dong):
        cap = re.findall(r'([\w@.]+)=("(?:[^"\\]|\\.)*"|\S*)', dong)
        if re.sub(r'[\w@.]+=(?:"(?:[^"\\]|\\.)*"|\S*)', "", dong).strip():
            raise ValueError("có chữ nằm ngoài các cặp khóa=giá trị")
        o = {k: re.sub(r"\\(.)", r"\1", v[1:-1]) if v[:1] == '"' else v for k, v in cap}
    if o is not None:
        khoa = {ten: next((k for k in ds if o.get(k) not in (None, "")), None) for ten, ds in _KHOA_LOG.items()}
        r = {ten: o[k] if k else None for ten, k in khoa.items()}
        m = _LUC.fullmatch(str(r["gio"] or "").strip())
        if not m or not r["muc"] or not r["dich_vu"]:
            raise ValueError("thiếu giờ, mức độ hoặc tên dịch vụ")
        luc, mui = _luc_log(m, r["mui"])
        con = {k: v for k, v in o.items() if k not in khoa.values() and v not in (None, "")}
        return {"gio_vn": luc, "mui_goc": mui, "muc": str(r["muc"]).upper(), "dich_vu": str(r["dich_vu"]), "ma_loi": str(r["ma_loi"] or ""),
                "noi_dung": str(r["chu"] or ""), "khac": json.dumps(con, ensure_ascii=False) if con else ""}
    dau = dong.startswith("[")
    m = _LUC.match(dong, 1 if dau else 0)
    if not m or dau and dong[m.end():m.end() + 1] != "]":
        raise ValueError("không bắt đầu bằng ngày giờ")
    d = _DONG_LOG.fullmatch(dong[m.end() + dau:])
    if not d:
        raise ValueError("không thấy mức độ và tên dịch vụ")
    chu = d[5].strip()
    ma = re.match(r"[\[(]([A-Za-z][A-Za-z_]*-?\d+)[\])]|([A-Z][A-Z_]*-\d+)\b", chu, re.A)
    luc, mui = _luc_log(m, None)
    return {"gio_vn": luc, "mui_goc": mui, "muc": d[1] or d[4], "dich_vu": d[2] or d[3], "ma_loi": ma and (ma[1] or ma[2]) or "", "noi_dung": chu, "khac": ""}


def doc_tep(tep):
    """(các bản ghi, các dòng không hiểu) của một tệp nhật ký."""
    ra, la, truoc = [], [], None
    with (gzip.open if tep.endswith(".gz") else open)(tep, "rb") as f:
        data = f.read(MAX_BYTE + 1)
    if len(data) > MAX_BYTE:
        raise ValueError("tệp quá lớn")
    for so, dong in enumerate(data.decode("utf-8-sig").split("\n"), 1):
        dong = dong.rstrip("\r")
        if not dong.strip():
            continue
        if dong[0] in " \t" or re.match(r"Caused by:|Traceback |\.\.\. \d+ more", dong):
            if truoc:
                truoc["dong_phu"].append(dong.strip())
            else:
                la.append((so, "dòng phụ không có dòng chính đứng trước", dong[:300]))
            continue
        try:
            truoc = {**_tach_dong(dong), "dong_phu": [], "dong": so}
            ra.append(truoc)
        except ValueError as e:
            truoc = None
            la.append((so, str(e), dong[:300]))
    return ra, la


def thu(tep, ten):
    """Bản ghi của `tep` nếu chắc chắn đây là nhật ký đọc được. Trả về (bản ghi hoặc None, dòng lạ, lý do không đọc được)."""
    la_log = bool(_TEN_LOG.search(ten))
    try:
        ra, la = doc_tep(tep)
    except Exception as e:  # một tệp hỏng không được làm hỏng cả lượt quét
        return None, [], f"{type(e).__name__}: {e}"[:200] if la_log else ""
    if ra and len(la) <= min(MAX_LA, 1 + len(ra) // 5) and (la_log or len(ra) >= 3):
        return [{**r, "tep": ten} for r in ra], [(ten, *x) for x in la], ""
    return None, [], f"{len(la)} dòng không tách được, ví dụ dòng {la[0][0]}: {la[0][1]}" if la_log and la else ""


def ghi(ban_ghi, dong_la, tep_ra):
    """Ghi bảng theo thứ tự thời gian; trả về {"mo_ta", "noi_dung"} để đưa vào memory."""
    ban_ghi = sorted(ban_ghi, key=lambda r: r["gio_vn"])
    # Một dạng giờ cho cả bảng, để script đọc bằng một khuôn.
    le = any(r["gio_vn"].microsecond for r in ban_ghi)
    ban_ghi = [{**r, "gio_vn": r["gio_vn"].isoformat(" ", "microseconds" if le else "seconds")} for r in ban_ghi]
    with open(tep_ra, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(COT)
        for r in ban_ghi:
            w.writerow([*(r[c] for c in COT[:6]), " | ".join(r["dong_phu"]), *(r[c] for c in COT[7:])])
    dem = Counter((r["dich_vu"], r["muc"]) for r in ban_ghi)
    theo = {}
    for (dv, muc), so in sorted(dem.items()):
        theo.setdefault(dv, []).append(f"{muc} {so}")
    lap = Counter(tuple(r[c] for c in COT[:6]) for r in ban_ghi)
    trung = sum(n - 1 for n in lap.values())
    dong = [
        f"Code đã đọc {len({r['tep'] for r in ban_ghi})} tệp nhật ký thành MỘT bảng: {tep_ra}, {len(ban_ghi)} bản ghi, từ {ban_ghi[0]['gio_vn']} đến {ban_ghi[-1]['gio_vn']}. "
        f"Script lấy bằng `doc_csv(\"{tep_ra}\")`; không cần mở hay tách lại các tệp đó.",
        f"Cột: {', '.join(COT)}.",
        f"- gio_vn: đã đổi sang giờ Việt Nam (UTC+7), dạng YYYY-MM-DD HH:MM:SS{'.ffffff' if le else ''}. Đừng cộng trừ múi giờ nữa. mui_goc: múi giờ ghi trong log.",
        "- dich_vu: tên nguyên văn trong log, chưa đổi theo bảng ánh xạ nào. dong_phu: stack trace đi kèm, không phải bản ghi riêng. khac: các trường còn lại.",
        "- Bảng gồm mọi bản ghi của mọi ngày, chưa lọc, chưa loại trừ gì: áp quy định của đề là việc của script.",
        "Số bản ghi theo tên dịch vụ và mức độ: " + "; ".join(f"{dv}: {', '.join(x)}" for dv, x in list(theo.items())[:40]) + (f"; và {len(theo) - 40} tên nữa" if len(theo) > 40 else ""),
    ]
    if thieu := sum(not r["mui_goc"] for r in ban_ghi):
        dong.append(f"CHÚ Ý: {thieu} bản ghi có mui_goc trống vì log không ghi múi giờ; gio_vn của chúng là giờ GIỮ NGUYÊN trong log. Tìm trong quy định xem log ghi theo giờ nào, là UTC thì phải cộng 7 giờ.")
    if trung:
        dong.append(f"CHÚ Ý: {trung} bản ghi trùng y hệt một bản ghi khác (có thể do xoay vòng log), chưa bỏ.")
    if dong_la:
        dong.append(f"CHÚ Ý: {len(dong_la)} dòng KHÔNG có trong bảng vì không hiểu, phải tự xét:")
        dong += [f"  {t}:{so} ({ly}): {chu}" for t, so, ly, chu in dong_la[:40]]
        if len(dong_la) > 40:
            dong.append(f"  (và {len(dong_la) - 40} dòng nữa)")
    vi_du = {}
    for r in ban_ghi:
        vi_du.setdefault(r["muc"], []).append(r)
    dong.append("Ví dụ mỗi mức độ:")
    dong += [f"  {r['gio_vn']} | {r['muc']} | {r['dich_vu']} | {r['ma_loi']} | {r['noi_dung'][:160]}" for ds in vi_du.values() for r in ds[:3]]
    return {"mo_ta": f"Bảng nhật ký {tep_ra}: {len(ban_ghi)} bản ghi, cột {', '.join(COT)}", "noi_dung": "\n".join(dong)}
