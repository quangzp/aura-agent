"""Đề lạ, viết SAU khi chốt bộ phép; nghiệp vụ không có trong bài public. Mỗi đề có lời giải tham chiếu bằng Python thường.

`mau`: bảng chỉ cho model xem vài dòng (chấm trên đủ dòng); bảng có lời văn phải đọc thì cho xem đủ.
"""
import collections
import random
from datetime import date, timedelta

DE = {}


def de(ten, dl, chu, mau=()):
    def g(f):
        DE[ten] = {"dl": dl, "de": chu.strip(), "mau": set(mau), "dung": f(dl)}
        return f
    return g


R = random.Random(7)
D = date.fromisoformat

# 1. Khấu hao, nhiều tầng điều kiện, mã lý do theo thứ tự ưu tiên
TS = [{"Mã TS": f"TS{i:02d}", "Nhóm": R.choice(["MAY_TINH", "XE", "NOI_THAT"]), "Nguyên giá": R.randrange(8, 90) * 1_000_000, "Ngày dùng": (date(2017, 3, 5) + timedelta(R.randrange(3200))).isoformat(),
       "Tình trạng": R.choice(["Tốt", "Hỏng", "Hỏng nặng", "Mất"]), "Biên bản": R.choice(["BB-1", "BB-2", None])} for i in range(1, 25)]


@de("thanh_ly_tai_san", {"tai_san": TS, "nhom": [{"Nhóm": "MAY_TINH", "Số năm": 4}, {"Nhóm": "XE", "Số năm": 8}, {"Nhóm": "NOI_THAT", "Số năm": 5}]}, """
Hôm nay 15/10/2026. Xét thanh lý từng tài sản. Khấu hao đều theo tháng: giá trị còn lại = nguyên giá x (1 - số tháng tròn đã dùng / tổng số tháng của nhóm), không thấp hơn 0, làm tròn tới 1.000 đồng. Tháng tròn là tháng đã đủ ngày (dùng từ 20/01 thì tới 19/02 là 0 tháng, tới 20/02 là 1 tháng).
Tài sản mất thì không thanh lý, mã MAT. Tài sản tốt thì không thanh lý, mã CON_TOT, trừ khi đã hết khấu hao. Tài sản hỏng (kể cả hỏng nặng) mà không có biên bản thì mã THIEU_BIEN_BAN. Còn lại được THANH_LY, giá sàn là 10% giá trị còn lại nhưng không dưới 200.000 đồng; riêng hỏng nặng thì giá sàn luôn là 200.000.
Trả về {mã tài sản: {"ket_qua": mã, "gia_san": số nguyên hoặc null}}.""", ["tai_san"])
def _(dl):
    nam = {x["Nhóm"]: x["Số năm"] for x in dl["nhom"]}
    ra = {}
    for t in dl["tai_san"]:
        a, b = D(t["Ngày dùng"]), D("2026-10-15")
        th = (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)
        n = nam[t["Nhóm"]] * 12
        con = max(0, int((t["Nguyên giá"] * (n - th) / n) / 1000 + 0.5) * 1000)
        tt = t["Tình trạng"]
        ma = "MAT" if tt == "Mất" else "CON_TOT" if tt == "Tốt" and th < n else "THIEU_BIEN_BAN" if tt.startswith("Hỏng") and not t["Biên bản"] else "THANH_LY"
        ra[t["Mã TS"]] = {"ket_qua": ma, "gia_san": None if ma != "THANH_LY" else 200000 if tt == "Hỏng nặng" else max(200000, con // 10)}
    return ra


# 2. Phân bổ theo thứ tự ưu tiên trong trần chung
HB = [{"Mã lớp": f"L{i:02d}", "Phòng": R.choice(["KD", "KT", "NS"]), "Mức": R.choice(["Bắt buộc", "Nên học", "Tự chọn"]), "Ngày gửi": (date(2026, 1, 2) + timedelta(i * 3 % 50)).isoformat(), "Chi phí": R.randrange(4, 30) * 500_000} for i in range(1, 22)]


@de("ngan_sach_dao_tao", {"de_nghi": HB, "han_muc": [{"Phòng": "KD", "Ngân sách": 30_000_000}, {"Phòng": "KT", "Ngân sách": 24_000_000}, {"Phòng": "NS", "Ngân sách": 15_000_000}]}, """
Cấp kinh phí đào tạo theo ngân sách từng phòng. Trong mỗi phòng xét lần lượt: Bắt buộc trước, rồi Nên học, rồi Tự chọn; cùng mức thì gửi trước xét trước, cùng ngày thì mã lớp nhỏ trước. Đủ tiền thì cấp trọn chi phí; không đủ thì bỏ qua lớp đó và xét tiếp lớp sau. Lớp Tự chọn chỉ được cấp nửa chi phí (và chỉ cần nửa đó là đủ).
Trả về {"cap": {mã lớp: số tiền được cấp, chỉ các lớp được cấp}, "con_lai": {phòng: ngân sách còn}}.""", ["de_nghi"])
def _(dl):
    con = {x["Phòng"]: x["Ngân sách"] for x in dl["han_muc"]}
    cap = {}
    for x in sorted(dl["de_nghi"], key=lambda x: (["Bắt buộc", "Nên học", "Tự chọn"].index(x["Mức"]), x["Ngày gửi"], x["Mã lớp"])):
        can = x["Chi phí"] // (2 if x["Mức"] == "Tự chọn" else 1)
        if can <= con[x["Phòng"]]:
            con[x["Phòng"]] -= can
            cap[x["Mã lớp"]] = can
    return {"cap": cap, "con_lai": con}


# 3. Xếp hạng theo nhóm, đồng hạng, có ghi chú phải đọc nghĩa
GC = {3: "đã nhận học bổng Vừ A Dính kỳ này", 5: "đang chờ nhập điểm môn cuối", 8: "bị nhắc nhở miệng vì đi muộn", 11: "cảnh cáo toàn trường ngày 12/4", 14: "vừa có quyết định khiển trách", 17: "được trường khác trao suất hỗ trợ học phí, chưa nhận tiền"}
SV = [{"MSSV": f"S{i:02d}", "Khoa": ["CNTT", "Kinh tế", "Luật"][i % 3], "Điểm TB": [8.5, 9.1, 8.2, 8.5, 7.9, 9.0, 8.8][i * 5 % 7], "Rèn luyện": 70 + i * 7 % 30, "Tín chỉ": 14 + i % 5, "Ghi chú": GC.get(i)} for i in range(1, 25)]


@de("xet_hoc_bong", {"sinh_vien": SV}, """
Xét học bổng khuyến khích, mỗi khoa 3 suất. Điều kiện: ít nhất 15 tín chỉ, điểm TB từ 8.0, rèn luyện từ 75. Loại sinh viên đang chịu kỷ luật bằng quyết định hoặc cảnh cáo (nhắc nhở miệng không tính là kỷ luật), và sinh viên đã nhận học bổng khác trong kỳ (chưa nhận tiền thì không tính là đã nhận).
Trong khoa xếp theo điểm TB giảm dần, bằng nhau thì rèn luyện cao hơn trước, vẫn bằng thì MSSV nhỏ trước. Mức: hạng 1 là 5.000.000; hai suất còn lại 3.000.000.
Trả về {khoa: [{"mssv": ..., "muc": số}, ... theo thứ hạng]}.""")
def _(dl):
    ra = collections.defaultdict(list)
    for s in sorted(dl["sinh_vien"], key=lambda s: (-s["Điểm TB"], -s["Rèn luyện"], s["MSSV"])):
        if s["Tín chỉ"] >= 15 and s["Điểm TB"] >= 8 and s["Rèn luyện"] >= 75 and s["MSSV"] not in ("S03", "S11", "S14") and len(ra[s["Khoa"]]) < 3:
            ra[s["Khoa"]].append({"mssv": s["MSSV"], "muc": 3_000_000 if ra[s["Khoa"]] else 5_000_000})
    return dict(ra)


# 4. Giá bậc thang, thay đồng hồ giữa kỳ
CS = [{"Hộ": f"H{i:02d}", "Loại hộ": R.choice(["Sinh hoạt", "Kinh doanh"]), "Số người": R.randrange(1, 9), "Chỉ số đầu": (a := R.randrange(100, 900)), "Chỉ số cuối": a + R.randrange(0, 75)} for i in range(1, 20)]


@de("tien_nuoc_bac_thang", {"chi_so": CS, "thay_dong_ho": [{"Hộ": "H04", "Chỉ số tháo": CS[3]["Chỉ số đầu"] + 12, "Chỉ số lắp": 0}, {"Hộ": "H09", "Chỉ số tháo": CS[8]["Chỉ số đầu"] + 5, "Chỉ số lắp": 3}],
    "gia": [{"Bậc": 1, "Từ trên": 0, "Đến": 10, "Đơn giá": 6000}, {"Bậc": 2, "Từ trên": 10, "Đến": 20, "Đơn giá": 7500}, {"Bậc": 3, "Từ trên": 20, "Đến": None, "Đơn giá": 9000}]}, """
Tính tiền nước tháng này cho mỗi hộ. Tiêu thụ = chỉ số cuối - chỉ số đầu. Hộ có thay đồng hồ trong kỳ thì Chỉ số cuối là của đồng hồ mới, tiêu thụ = (chỉ số tháo - chỉ số đầu) + (chỉ số cuối - chỉ số lắp).
Hộ sinh hoạt tính theo bậc thang trong bảng giá: mỗi phần m3 thuộc bậc nào nhân đơn giá bậc đó. Hộ sinh hoạt trên 4 người thì mỗi người vượt quá 4 được cộng thêm 3 m3 vào hạn mức bậc 1 (mốc cuối bậc 1 và bậc 2 cùng lùi ra). Hộ kinh doanh tính đồng giá 12.000 đ/m3. Cộng phí bảo vệ môi trường 10%, rồi làm tròn tới đồng.
Trả về {hộ: tổng tiền}.""", ["chi_so"])
def _(dl):
    th = {x["Hộ"]: x for x in dl["thay_dong_ho"]}
    ra = {}
    for h in dl["chi_so"]:
        n = h["Chỉ số cuối"] - h["Chỉ số đầu"]
        if t := th.get(h["Hộ"]):
            n = t["Chỉ số tháo"] - h["Chỉ số đầu"] + h["Chỉ số cuối"] - t["Chỉ số lắp"]
        m = 10 + 3 * max(0, h["Số người"] - 4)
        tien = n * 12000 if h["Loại hộ"] == "Kinh doanh" else min(n, m) * 6000 + min(max(n - m, 0), 10) * 7500 + max(n - m - 10, 0) * 9000
        ra[h["Hộ"]] = (tien * 11 + 5) // 10
    return ra


# 5. Chỉ đọc rồi chép, không tính
TH = [{"Số": 1, "Nội dung": "Kính gửi anh Tuấn, buổi khám sức khỏe định kỳ dời từ 8h ngày 12/11 sang 14h ngày 13/11/2026, vẫn tại Phòng khám Đa khoa An Bình. Mọi người nhịn ăn 6 tiếng. Lan - Hành chính (0912 000 111)."},
      {"Số": 2, "Nội dung": "Phòng Kế toán báo: họp quyết toán lúc 9 giờ 30 ngày 5/12/2026 ở phòng 302. Phòng 301 đang sửa nên không dùng. Đầu mối: chị Hoa, máy lẻ 215."},
      {"Số": 3, "Nội dung": "Hủy buổi tập huấn PCCC ngày 20/11/2026. Lịch mới sẽ báo sau. Bộ phận An toàn."},
      {"Số": 4, "Nội dung": "Tiệc tất niên tổ chức 18:00 ngày 28/12/2026, nhà hàng Sen Vàng (không phải Sen Hồng như thư trước). Đăng ký với Minh, 0987 222 333."}]


@de("trich_thong_bao", {"thu": TH}, """
Đọc các thư thông báo và lập lịch sự kiện. Trả về danh sách theo thứ tự số thư, mỗi thư một phần tử:
{"so": số thư, "ngay": "YYYY-MM-DD" hoặc null, "gio": "HH:MM" hoặc null, "dia_diem": tên địa điểm hoặc null, "nguoi_lien_he": tên riêng hoặc null, "trang_thai": "DIEN_RA" hoặc "HUY"}.
Dùng ngày giờ mới nhất nếu có dời. Sự kiện bị hủy thì các trường ngay, gio, dia_diem, nguoi_lien_he là null. Tên người bỏ chữ anh, chị.""")
def _(dl):
    k = ("so", "ngay", "gio", "dia_diem", "nguoi_lien_he", "trang_thai")
    return [dict(zip(k, v)) for v in [(1, "2026-11-13", "14:00", "Phòng khám Đa khoa An Bình", "Lan", "DIEN_RA"), (2, "2026-12-05", "09:30", "phòng 302", "Hoa", "DIEN_RA"), (3, None, None, None, None, "HUY"), (4, "2026-12-28", "18:00", "nhà hàng Sen Vàng", "Minh", "DIEN_RA")]]


# 6. Ngày làm việc, nghỉ lễ
TB = [{"Thiết bị": f"TB{i:02d}", "Loại": R.choice(["Thang máy", "Điều hòa", "Máy phát"]), "Lần gần nhất": (date(2026, 1, 3) + timedelta(R.randrange(200))).isoformat(), "Ngừng dùng": R.choice([None, None, None, "x"])} for i in range(1, 23)]


@de("lich_bao_tri", {"thiet_bi": TB, "chu_ky": [{"Loại": "Thang máy", "Tháng": 1}, {"Loại": "Điều hòa", "Tháng": 3}, {"Loại": "Máy phát", "Tháng": 6}], "ngay_le": [{"Ngày": "2026-04-30"}, {"Ngày": "2026-05-01"}, {"Ngày": "2026-09-02"}, {"Ngày": "2026-09-01"}]}, """
Lập lịch bảo trì kế tiếp cho thiết bị còn dùng (cột Ngừng dùng đánh dấu x là đã ngừng). Ngày kế tiếp = lần gần nhất cộng đủ số tháng của chu kỳ. Nếu rơi vào thứ Bảy, Chủ nhật hoặc ngày lễ thì dời tới ngày làm việc gần nhất phía sau. Hôm nay 20/07/2026: ngày kế tiếp (sau khi dời) trước hôm nay là QUA_HAN, trong vòng 14 ngày kể từ hôm nay (tính cả ngày thứ 14) là SAP_TOI, còn lại là CHUA_TOI.
Trả về {"lich": {mã thiết bị: {"ngay": "YYYY-MM-DD", "trang_thai": mã}}, "qua_han_theo_loai": {loại: số thiết bị quá hạn, đủ cả ba loại kể cả bằng 0}}.""", ["thiet_bi"])
def _(dl):
    ck, le = {x["Loại"]: x["Tháng"] for x in dl["chu_ky"]}, {D(x["Ngày"]) for x in dl["ngay_le"]}
    import calendar
    lich, dem = {}, {x: 0 for x in ck}
    for t in dl["thiet_bi"]:
        if t["Ngừng dùng"]:
            continue
        a = D(t["Lần gần nhất"])
        y, m = divmod(a.month - 1 + ck[t["Loại"]], 12)
        d = date(a.year + y, m + 1, min(a.day, calendar.monthrange(a.year + y, m + 1)[1]))
        while d.weekday() >= 5 or d in le:
            d += timedelta(1)
        n = (d - date(2026, 7, 20)).days
        tt = "QUA_HAN" if n < 0 else "SAP_TOI" if n <= 14 else "CHUA_TOI"
        dem[t["Loại"]] += n < 0
        lich[t["Thiết bị"]] = {"ngay": d.isoformat(), "trang_thai": tt}
    return {"lich": lich, "qua_han_theo_loai": dem}


# 7. Tách ô nhiều lựa chọn, đếm và tỷ lệ
KS = [{"Phiếu": i, "Chi nhánh": R.choice(["Hà Nội", "Huế", "Cần Thơ"]), "Hài lòng": R.choice([1, 2, 3, 4, 5, None]), "Lý do": R.choice(["Giá; Chất lượng", "Giá", "Phục vụ;Giá", "Chất lượng; Phục vụ; Vị trí", "", "Vị trí"]), "Thử": R.choice(["", "", "", "test"])} for i in range(1, 41)]


@de("tong_hop_khao_sat", {"phieu": KS}, """
Tổng hợp khảo sát khách hàng. Bỏ các phiếu thử (cột Thử ghi test). Cột Lý do có thể có nhiều lý do ngăn bởi dấu chấm phẩy.
Trả về {"so_phieu": số phiếu hợp lệ, "diem_tb": {chi nhánh: điểm hài lòng trung bình, bỏ phiếu không chấm, làm tròn 2 chữ số}, "ly_do": [{"ly_do": ..., "so_phieu": số phiếu có nêu, "ty_le": phần trăm trên tổng phiếu hợp lệ, làm tròn 1 chữ số}] xếp theo số phiếu giảm dần, bằng nhau thì theo tên lý do tăng dần}.""", ["phieu"])
def _(dl):
    p = [x for x in dl["phieu"] if not x["Thử"]]
    d, c = collections.defaultdict(list), collections.Counter()
    for x in p:
        if x["Hài lòng"] is not None:
            d[x["Chi nhánh"]].append(x["Hài lòng"])
        c.update({y.strip() for y in x["Lý do"].split(";") if y.strip()})
    r = lambda x, n: int(x * 10**n + 0.5 + 1e-9) / 10**n
    return {"so_phieu": len(p), "diem_tb": {k: r(sum(v) / len(v), 2) for k, v in d.items()}, "ly_do": [{"ly_do": k, "so_phieu": n, "ty_le": r(n * 100 / len(p), 1)} for k, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))]}


# 8. Đối soát hai nguồn, mã viết khác kiểu
VD = [{"Vận đơn": f"VN-{1000 + i}", "Tiền thu hộ": R.randrange(2, 40) * 50_000, "Trạng thái": R.choice(["Đã phát", "Đã phát", "Hoàn", "Đang phát"])} for i in range(1, 23)]
DS = [{"Mã vận đơn": v["Vận đơn"].replace("-", " " if i % 2 else "").lower() if i % 3 else v["Vận đơn"], "Đã chuyển": v["Tiền thu hộ"] - (50_000 if i % 7 == 0 else 0)} for i, v in enumerate(VD) if v["Trạng thái"] == "Đã phát" and i % 5 or i in (4, 13)] + [{"Mã vận đơn": "vn 2001", "Đã chuyển": 300_000}]


@de("doi_soat_thu_ho", {"cong_ty": VD, "hang_van_chuyen": DS}, """
Đối soát tiền thu hộ giữa sổ công ty và bảng kê của hãng vận chuyển. Mã vận đơn hai bên viết khác kiểu (hoa thường, dấu gạch, dấu cách) nhưng là một mã. Chỉ đơn Đã phát mới phải thu tiền.
Kết luận: đơn phải thu mà bảng kê không có -> CHUA_CHUYEN, chênh lệch là số tiền phải thu; có mà số tiền khác -> LECH, chênh lệch = phải thu - đã chuyển; đơn không phải thu (Hoàn, Đang phát) mà bảng kê có, hoặc mã không có trong sổ -> THUA, chênh lệch = số âm của tiền đã chuyển. Đơn khớp thì không nêu.
Trả về {"chi_tiet": [{"van_don": mã viết theo kiểu VN-1234, "loi": mã, "chenh_lech": số}] xếp theo mã vận đơn, "tong_chenh_lech": tổng}.""", ["cong_ty", "hang_van_chuyen"])
def _(dl):
    import re
    g = lambda s: "VN-" + re.search(r"\d+", s).group()
    b = {g(x["Mã vận đơn"]): x["Đã chuyển"] for x in dl["hang_van_chuyen"]}
    ra = []
    for v in dl["cong_ty"]:
        m, t = v["Vận đơn"], b.pop(v["Vận đơn"], None)
        if v["Trạng thái"] == "Đã phát":
            if t is None:
                ra.append((m, "CHUA_CHUYEN", v["Tiền thu hộ"]))
            elif t != v["Tiền thu hộ"]:
                ra.append((m, "LECH", v["Tiền thu hộ"] - t))
        elif t is not None:
            ra.append((m, "THUA", -t))
    ra += [(m, "THUA", -t) for m, t in b.items()]
    ra.sort()
    return {"chi_tiet": [{"van_don": a, "loi": x, "chenh_lech": c} for a, x, c in ra], "tong_chenh_lech": sum(c for *_, c in ra)}


# 9. Quyết định phụ thuộc quyết định trước: xếp phòng
HP = [{"Mã": f"H{i:02d}", "Bắt đầu": f"{8 + i * 3 % 8:02d}:{'00' if i % 2 else '30'}", "Phút": R.choice([30, 60, 90]), "Số người": R.randrange(3, 28)} for i in range(1, 15)]


@de("xep_phong_hop", {"yeu_cau": HP, "phong": [{"Phòng": "A", "Sức chứa": 8}, {"Phòng": "B", "Sức chứa": 15}, {"Phòng": "C", "Sức chứa": 30}]}, """
Xếp phòng họp trong ngày. Xét yêu cầu theo giờ bắt đầu, cùng giờ thì đông người hơn xét trước, vẫn bằng thì mã nhỏ trước. Mỗi yêu cầu lấy phòng nhỏ nhất đủ chỗ mà trống suốt khung giờ (cuộc trước kết thúc đúng lúc cuộc sau bắt đầu thì không trùng). Không có phòng nào thì là null.
Trả về {mã yêu cầu: tên phòng hoặc null}.""", ["yeu_cau"])
def _(dl):
    p = lambda s: int(s[:2]) * 60 + int(s[3:])
    lich, ra = collections.defaultdict(list), {}
    for y in sorted(dl["yeu_cau"], key=lambda y: (y["Bắt đầu"], -y["Số người"], y["Mã"])):
        a = p(y["Bắt đầu"])
        z = a + y["Phút"]
        ra[y["Mã"]] = next((q["Phòng"] for q in sorted(dl["phong"], key=lambda q: q["Sức chứa"]) if q["Sức chứa"] >= y["Số người"] and all(z <= c or a >= d for c, d in lich[q["Phòng"]])), None)
        if ra[y["Mã"]]:
            lich[ra[y["Mã"]]].append((a, z))
    return ra


# 10. Quy định sửa đổi nhau, hiệu lực theo ngày
XE = [{"Chuyến": f"X{i:02d}", "Ngày": (date(2026, 2, 20) + timedelta(i * 2)).isoformat(), "Loại xe": R.choice(["4 chỗ", "7 chỗ", "Tải"]), "Km": R.randrange(20, 420), "Ghi chú": R.choice(["", "", "qua đêm", "xe cá nhân"])} for i in range(1, 26)]


@de("dinh_muc_xang", {"chuyen": XE}, """
Tính tiền xăng được thanh toán của mỗi chuyến.
Điều 1. Định mức lít/100 km: xe 4 chỗ 8, xe 7 chỗ 11, xe tải 15. Từ ngày 10/03/2026, định mức xe 7 chỗ là 10 và xe tải là 14 (Quyết định sửa đổi số 1).
Điều 2. Giá xăng 21.000 đ/lít; chuyến từ ngày 01/04/2026 áp giá 22.500 đ/lít.
Điều 3. Chuyến dưới 30 km không thanh toán, trừ xe tải. Chuyến trên 300 km thì phần km vượt 300 chỉ tính 80%.
Điều 4. Chuyến qua đêm được cộng 150.000 đ, trừ chuyến không được thanh toán. Xe cá nhân chỉ được 70% tiền xăng.
Mỗi chuyến làm tròn xuống tới 1.000 đ. Trả về {"chuyen": {mã: tiền, không thanh toán thì 0}, "theo_loai": {loại xe: tổng}}.""", ["chuyen"])
def _(dl):
    ra, tong = {}, collections.Counter()
    for x in dl["chuyen"]:
        l, km, n = x["Loại xe"], x["Km"], x["Ngày"]
        dm = {"4 chỗ": 8, "7 chỗ": 10 if n >= "2026-03-10" else 11, "Tải": 14 if n >= "2026-03-10" else 15}[l]
        if km < 30 and l != "Tải":
            t = 0
        else:
            q10 = min(km, 300) * 10 + max(km - 300, 0) * 8
            t = q10 * dm * (22500 if n >= "2026-04-01" else 21000) * (7 if x["Ghi chú"] == "xe cá nhân" else 10) // 10000 + (150000 if x["Ghi chú"] == "qua đêm" else 0)
            t = t // 1000 * 1000
        ra[x["Chuyến"]] = t
        tong[l] += t
    return {"chuyen": ra, "theo_loai": dict(tong)}


def mo_ta(d):
    ra = []
    for t, m in d["dl"].items():
        het = t not in d["mau"]
        ra.append(f"Bảng `{t}`: {len(m)} dòng" + ("" if het else ", chỉ in 3 dòng mẫu; code sẽ chạy trên đủ dòng"))
        if not het:
            for c in m[0]:
                g = list(dict.fromkeys(x[c] for x in m))
                if len(g) <= 12:
                    ra.append(f"- cột {c}: các giá trị " + " | ".join("null" if x is None else repr(x) if x == "" else str(x) for x in g))
        ra += [__import__("json").dumps(x, ensure_ascii=False) for x in (m if het else m[:3])]
    return "\n".join(ra)


if __name__ == "__main__":
    for k, v in DE.items():
        print(k, str(v["dung"])[:260], "\n")
