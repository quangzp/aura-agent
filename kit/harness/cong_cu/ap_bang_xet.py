#!/usr/bin/env python3
"""Chạy module bảng xét trên trọn dữ liệu rồi kiểm: python3 ap_bang_xet.py MODULE.py THƯ_MỤC_DỮ_LIỆU TỆP_KẾT_QUẢ... [--chung-tu TÊN|TÊN_KHÁC...]

`lap_bang(dl)` ra bảng mỗi dòng một đối tượng, mỗi cột một điều kiện; `quyet(bang)` chỉ thấy bảng đó và trả về {tệp: nội dung}.
Dòng bắt đầu bằng "CHƯA ĐẠT" là lỗi phải sửa, chưa có kết quả. Dòng "XEM LẠI" là nguồn không được dùng tới mà cũng không khai lý do:
kết quả vẫn được ghi, nhưng người viết phải xem có bỏ sót không.
"""
import copy
import glob
import json
import os
import re
import runpy
import sys
import traceback

from ap_quy_tac import CO_SAN, HONG, XEM, doc_quy_dinh, ghi, ve_sot


class DuLieu(dict):
    """dict {tập: các dòng} nhớ tập nào đã được mở ra."""

    def __init__(self, *a):
        super().__init__(*a)
        self.da_mo = set()

    def __getitem__(self, k):
        if k not in self:
            raise KeyError(f"không có tập {k!r}; các tập: {', '.join(self)}")
        self.da_mo.add(k)
        return super().__getitem__(k)

    def get(self, k, mac_dinh=None):
        return self[k] if k in self else mac_dinh


def viec_trong(kq):
    """Các ô chuỗi rỗng trong danh sách việc: người bấm không biết phải điền gì."""
    viec = kq.get("viec") if isinstance(kq, dict) else None
    o = [f"việc {i} ({' '.join(str(x) for x in v.values() if isinstance(x, (str, int)) and x != '')[:80]}): `{k}` để trống" for i, v in enumerate(viec or [], 1) if isinstance(v, dict) for k, x in v.items() if x == ""]
    return o[:10]


MA = re.compile(r"\b[A-Za-z]{1,6}-?\d{2,}[\w-]*\b")


def viec_sot(kq):
    """Mục có kết luận mà không có việc nào: thường là quên bấm duyệt, đóng, chứ không phải được để nguyên."""
    if not isinstance(kq, dict) or not isinstance(kq.get("viec"), list) or not isinstance(kq.get("ket_luan"), (dict, list)):
        return []
    khoa = []  # chỉ tính mã đứng làm khóa hoặc làm phần tử danh sách: mã nằm trong thông tin kèm theo thì không phải mục phải làm

    def di(v, sau=0):
        if isinstance(v, dict):
            for k, x in v.items():
                if MA.fullmatch(str(k)):
                    khoa.append(k)
                elif sau < 3:
                    di(x, sau + 1)
        elif isinstance(v, list):
            khoa.extend(x for x in v if isinstance(x, str) and MA.fullmatch(x))
    di(kq["ket_luan"])
    chu = json.dumps(kq["viec"], ensure_ascii=False)
    sot = [k for k in dict.fromkeys(khoa) if k not in chu]
    return [f"có kết luận cho {', '.join(sot[:12])} nhưng `viec` không có thao tác nào cho các mục này; đề có bắt duyệt, từ chối, đóng, gửi gì cho chúng không?"] if sot else []


MA_LY_DO = re.compile(r"[A-Z]{2,}(?:_[A-Z0-9]+)+")


def dong_roi(bang, kq, quy_dinh):
    """Dòng đã được gán một mã kết luận có trong quy định mà không có mặt ở đâu trong kết quả: hàm quyết nhảy qua nó không báo."""
    cot = [c for c in bang[0] if len({str(d.get(c)) for d in bang}) == len(bang) and all(isinstance(d.get(c), str) and re.search(r"\d", d[c]) for d in bang)]
    chu, roi = json.dumps(kq, ensure_ascii=False, default=str), []
    for d in bang if cot else []:
        ma = [v for v in d.values() if isinstance(v, str) and MA_LY_DO.fullmatch(v) and v in quy_dinh]
        if ma and not any(d[c] in chu for c in cot):
            roi.append(f"{d[cot[0]]} ({', '.join(dict.fromkeys(ma))})")
    return [f"bảng xét đã gán mã cho {len(roi)} dòng nhưng kết quả không nhắc tới: {'; '.join(roi[:12])}. Đề có đòi ghi các mục này kèm mã đó không?"] if roi else []


def cot_trong(bang):
    """Cột không có giá trị ở dòng nào: thường là tra sai tên cột hoặc tách chữ hụt, chứ không phải dữ liệu trống thật."""
    trong = [c for c in bang[0] if all(d.get(c) in (None, "", [], {}, ()) for d in bang)] if len(bang) > 1 else []
    return [f"cột {trong[:8]} trống ở mọi dòng của bảng xét; do tra sai, tách chữ hụt, hay dữ liệu trống thật?"] if trong else []


def chua_dung(dl, script, chung_tu, khong_dung):
    """Tên các nguồn chưa được mở hay nhắc tới mà cũng chưa khai lý do. Cấu hình giao diện thì không tính."""
    ra = [f"tập `{t}` ({len(dict.__getitem__(dl, t))} mục)" for t in dl if t not in dl.da_mo and not khong_dung.get(t) and not t.startswith("cau_hinh_")]
    return ra + [f"chứng từ `{t.split('|')[0]}`" for t in chung_tu if not any(x in script for x in t.split("|"))]


def main():
    a = sys.argv[1:]
    chung_tu = a[a.index("--chung-tu") + 1:] if "--chung-tu" in a else []
    tep = [x for x in a[2:len(a) - len(chung_tu)] if x != "--chung-tu"]
    dl = {os.path.basename(p)[:-5]: json.load(open(p, encoding="utf-8")) for p in sorted(glob.glob(os.path.join(a[1], "*.json")))}
    try:
        with open(a[0], encoding="utf-8") as f:
            script = f.read()
        m = runpy.run_path(a[0], init_globals=CO_SAN, run_name="bang_xet")
        vao = DuLieu(copy.deepcopy(dl))
        bang = m["lap_bang"](vao)
        khong_dung, luat = m.get("KHONG_DUNG") or {}, doc_quy_dinh(a[1])
        loi = []
        if not isinstance(bang, list) or not bang or not all(isinstance(d, dict) for d in bang):
            loi = ["`lap_bang` phải trả về một list các dict, không rỗng: mỗi đối tượng phải xét là một dòng"]
        else:
            print(f"Bảng xét: {len(bang)} dòng")
            for d in bang[:40]:
                print(json.dumps(d, ensure_ascii=False, default=str)[:900])
            for t, ly_do in khong_dung.items():
                print(f"- không dùng {t}: {ly_do}")
        if not loi:
            print("Kết quả:")
            loi += ghi(kq := m["quyet"](bang), tep)
            kq = kq.get(tep[0], kq) if isinstance(kq, dict) else kq
            for x in cot_trong(bang) + viec_trong(kq) + viec_sot(kq) + chua_dung(vao, script, chung_tu, khong_dung) + dong_roi(bang, kq, luat) + ve_sot(dl, script, luat) if not loi else []:
                print(XEM + x)
    except Exception:
        loi = ["script lỗi:\n" + "\n".join(traceback.format_exc().strip().splitlines()[-6:])]
    for x in loi:
        print(HONG + x)


if __name__ == "__main__":
    main()
