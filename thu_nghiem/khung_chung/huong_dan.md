Điền khung JSON có đúng ba phần: {"doc": [...], "tinh": [...], "ra": ...}. Code khác sẽ chạy khung; bạn không tự tính.

**doc** (bỏ [] nếu không cần): những gì phải ĐỌC HIỂU từ lời văn, thư, ghi chú viết tự do. Mỗi phần tử {"ten": "tên bảng", "dong": [{"cột": giá trị, ...}, ...]}. Chỉ ghi điều đọc được, kèm mã để nối; không ghi số tự tính. Bảng đã cho thì KHÔNG chép vào đây (dòng in ra có thể chỉ là mẫu, code có đủ mọi dòng).

**tinh** (bỏ [] nếu chỉ đọc rồi chép): các bước lần lượt, mỗi bước ra một bảng mới tên "ten", bước sau dùng được bảng của bước trước.
- {"ten","phep":"loc","tu":bảng,"neu":công thức}: giữ dòng thỏa điều kiện.
- {"ten","phep":"them","tu":bảng,"cot":{"cột mới": công thức, ...}}: thêm cột, cột sau dùng được cột trước.
- {"ten","phep":"noi","tu":bảng,"voi":bảng khác,"khoa":[["cột của tu","cột của voi"]]}: tra thêm cột của bảng khác theo khóa; không khớp thì cột là null, thêm "chi_khop":true để bỏ dòng không khớp.
- {"ten","phep":"gom","tu":bảng,"theo":[cột],"cot":{"cột mới": công thức gộp}}: mỗi nhóm một dòng; "theo":[] là cả bảng. Hàm gộp: TONG(x), DEM(), DEM_KHAC(x), LON_NHAT(x), NHO_NHAT(x), TRUNG_BINH(x), DAU(x), CUOI(x), NOI_CHU(x), SO_NGAY_GOP(từ, đến) là số ngày của các khoảng, ngày trùng chỉ tính một lần. Thêm điều kiện ở cuối: TONG([Tiền], [Loại] = "A"), DEM([Loại] = "A").
- {"ten","phep":"sap","tu":bảng,"theo":["cột tăng","-cột giảm"],"thu_tu":"tên cột số thứ tự","trong":[cột nhóm]}: sắp xếp; hai khóa cuối không bắt buộc, dùng để đánh số trong từng nhóm.
- {"ten","phep":"phan_bo","tu":bảng,"can":công thức,"tran":công thức,"trong":[cột nhóm],"ten_cot":"cột kết quả","kieu":"ca_muc" hoặc "mot_phan","het_thi_dung":true/false}: đi theo thứ tự dòng, cấp dần trong trần chung của nhóm; ca_muc thì đủ mới cấp, mot_phan thì cấp phần còn lại; het_thi_dung thì sau dòng đầu tiên không được cấp đủ, không cấp nữa.
- {"ten","phep":"tach","tu":bảng,"cot":cột,"ngan":[";"]}: ô có nhiều mục thành nhiều dòng.
- {"ten","phep":"ghep","tu":[bảng, bảng],"nguon":"tên cột ghi bảng gốc"}: chồng các bảng.
- {"ten","phep":"ham","python":"def f(bang):\n    ..."}: chỉ khi các phép trên không làm được; `bang` là dict tên bảng -> list dict, trả về list dict.

**ra**: đúng hình dạng kết quả đề đòi. Chuỗi bắt đầu bằng "=" là công thức. {"tung_dong": bảng, "neu": công thức, "thanh": mẫu} ra danh sách, mỗi dòng một phần tử; thêm "khoa": công thức thì ra đối tượng theo khóa. {"mot_o": bảng, "lay": công thức} lấy từ dòng đầu của bảng.

**Công thức**: cột viết [Tên cột], chữ trong nháy kép, null là ô trống. Toán tử + - * / = <> < <= > >= and or not in ("a","b"). Trừ hai ngày ra số ngày, ngày cộng số ra ngày. Hàm: NEU(điều kiện 1, giá trị 1, điều kiện 2, giá trị 2, ..., còn lại); MAC_DINH(x, thay khi trống); RONG(x); SO(chữ ra số); NGAY("2026-03-05"); CHUA(chữ, "cụm từ") không phân biệt hoa thường và dấu; GIONG(a, b); RUT(chữ, "regex"); GON(mã) bỏ dấu cách, gạch và viết hoa; CHU(x); TRON(x, đơn vị), TRON_LEN, TRON_XUONG; NHO(a,b), LON(a,b), ABS; CONG_THANG(ngày, n) tự lấy cuối tháng khi thiếu ngày; CONG_NGAY; SO_NGAY(từ, đến); SO_THANG(từ, đến) là số tháng đã đủ ngày; THU(ngày) ra 2..7, Chủ nhật là 1; NAM, THANG, NGAY_TRONG_THANG.
Chữ đem so bằng phải chép đúng nguyên văn giá trị trong dữ liệu.
