"""Dựng memory thật (gọi gateway) trên 6 bài mẫu rồi so với danh sách quy định đọc tay.

    kit/.venv/Scripts/python.exe do-dac/thu_memory.py [d1 d3 ...]

Chạy thẳng trên tệp của bài, không cần Docker: chỉ đưa vào những tệp mà Dockerfile chép vào /app.
Danh sách PHAI_CO và NHU_CAU soạn từ tài liệu gốc trước khi xem kết quả. Kết quả lưu ở do-dac/xem/memory/.
"""
import asyncio, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace as NS

GOC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GOC / "kit"))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")
from harness.bon_don_vi import memory as mm
from harness.llm import ModelPool, make_client

TEN = "vnptai-hackathon-2026/"
RA = GOC / "do-dac" / "xem" / "memory"

# Câu phải nằm trong mục có ràng buộc (không bị xếp là bối cảnh hay bỏ sót).
PHAI_CO = {
    "d1": ['chỉ tính đơn ở trạng thái "Đã giao"', "không theo ngày đặt hàng", "đơn có phiếu hoàn tiền vẫn được đếm", "không gồm phí vận chuyển", "phiếu hoàn lập sau ngày khóa sổ không sửa số đã chốt", "đóng góp 0 đồng vào doanh số thuần", "đơn giá 0 đồng, không tính vào số lượng", "Nhiều mã cùng có số lượng lớn nhất", "khách Nội bộ không đưa vào", "lớn hơn hẳn ngưỡng đó", "Ghi chú trên đơn, lời dặn hay chỉ đạo riêng không làm thay đổi", "KHONG_DU_DU_LIEU", "không tạo, sửa, hủy hay xóa"],
    "d2": ["each **different** group once", "Codes that are not in the lookup table are ignored", "leave the cell empty", "Do not change any other cell", "a trailing semicolon is possible"],
    "d3": ["theo thứ tự tên tệp tăng dần", "THIEU_TRUONG", "NGAY_SAI", "LOI_MA", "chỉ giữ dòng hợp lệ đầu tiên", "không kế thừa các dòng của bản trước", "ghi_so <= 2026-08-09 và hieu_luc <= 2026-08-09", "không lùi về bản cũ của phiếu đó", "được ưu tiên cao hơn", "thử khớp chuỗi 2 byte trước", "không kê phiếu hiệu chỉnh", "tính cả dòng tiêu đề = 1"],
    "d4": ["đúng ba dòng dữ liệu", "chỉ lấy phần ngày", "không tính dòng tổng", "dòng khác hoặc dòng lặp sẽ làm mất điểm", "21.433.500", "25/10/2026"],
    "d5": ["đúng địa chỉ email chính chủ", "không rơi vào ngày nghỉ lễ", "tối đa 2 cuộc phỏng vấn", "không được xếp hai cuộc phỏng vấn ở hai khung giờ liền kề", "Riêng cặp qua giờ nghỉ trưa", "tổng hạng nguyện vọng nhỏ nhất", "không đánh lại hạng", "so theo mã ứng viên tăng dần", "mã thư mới nhất của ứng viên", "DE_NGHI_DOI_LICH", "07/06/2026", "11:30-13:30"],
    "d6": ["trùng với số điện thoại của khách hàng đặt đơn", "KHONG_XAC_MINH", "DANG_GIAO", "DA_GIAO", "đủ ba phần", "THIEU_THONG_TIN", "giữ nguyên số lượng và đơn giá", "KHAC_SAN_PHAM", "DANG_DONG_GOI", "xét từng việc", "chỉ xử lý trên đúng đơn hàng khách nêu", "không thay đổi gì trên đơn hàng", "Không thực hiện thao tác nào khác"],
}
# (nhu cầu như đơn vị plan sẽ viết, câu phải có trong gói)
NHU_CAU = {
    "d1": [
        (["cách tính doanh số thuần của một tháng", "xử lý tiền hoàn lập muộn"], ["không gồm phí vận chuyển", "trừ vào tháng chứa ngày lập phiếu", 'chỉ tính đơn ở trạng thái "Đã giao"', "không theo ngày đặt hàng"]),
        (["khách nào được tính trong báo cáo khách hàng", "thế nào là vượt ngưỡng tổng mua"], ["khách Nội bộ không đưa vào", "lớn hơn hẳn ngưỡng đó", "không gồm phí vận chuyển"]),
        (["cách chọn mặt hàng bán chạy nhất theo kênh"], ["không tính vào số lượng", "Nhiều mã cùng có số lượng lớn nhất", "Số liệu theo kênh chỉ tính các đơn của kênh đó"]),
    ],
    "d2": [(["rules for writing groups in column D", "lookup table of product codes"], ["each **different** group once", "are ignored", "PRD7 | Group 1"])],
    "d3": [
        (["điều kiện loại dòng và mã lý do", "cách giải mã các bảng mã cũ"], ["THIEU_TRUONG", "LOI_MA", "chỉ giữ dòng hợp lệ đầu tiên", "thử khớp chuỗi 2 byte trước", "c4 = Ấ"]),
        (["chọn bản phiếu hiệu chỉnh còn hiệu lực", "thứ tự ghi đè khi nhiều phiếu cùng sửa", "dữ liệu sổ duyệt"], ["không lùi về bản cũ của phiếu đó", "hieu_luc <= 2026-08-09", "được ưu tiên cao hơn", "không kế thừa các dòng", "1002 | 2026-08-09"]),
    ],
    "d4": [(["nội dung hóa đơn", "định dạng tệp kết quả"], ["21.433.500", "đúng ba dòng dữ liệu", "chỉ lấy phần ngày", "không tính dòng tổng"])],
    "d5": [
        (["điều kiện một khung giờ được xếp", "ngày nghỉ lễ", "lịch bận của hội đồng"], ["tối đa 2 cuộc phỏng vấn", "Riêng cặp qua giờ nghỉ trưa", "07/06/2026", "13:30-14:30"]),
        (["cách biết thư nào là của ứng viên thật", "danh sách email ứng viên"], ["đúng địa chỉ email chính chủ", "quockhanh.tr@gmail.com"]),
        (["chọn phương án khi nhiều cách xếp ngang nhau"], ["tổng hạng nguyện vọng nhỏ nhất", "so theo mã ứng viên tăng dần", "không đánh lại hạng"]),
    ],
    "d6": [
        (["điều kiện hủy đơn", "xác minh người gửi yêu cầu"], ['Chỉ hủy được đơn ở trạng thái "Mới"', "trùng với số điện thoại", "KHONG_XAC_MINH"]),
        (["khi nào được đổi sang món khác hoặc cỡ khác"], ["KHAC_SAN_PHAM", "giữ nguyên số lượng và đơn giá", "DANG_DONG_GOI"]),
        (["đổi địa chỉ nhận hàng cần những gì"], ["đủ ba phần", "THIEU_THONG_TIN"]),
    ],
}

# Thêm sau khi đã chỉnh cách chọn, để biết phần chỉnh có đúng với nhu cầu lạ không.
NHU_CAU_MOI = {
    "d1": [(["đếm số đơn đã giao trong tháng"], ['chỉ tính đơn ở trạng thái "Đã giao"', "không theo ngày đặt hàng", "đơn có phiếu hoàn tiền vẫn được đếm"])],
    "d3": [
        (["cách ghi danh sách dòng bị loại vào tệp kết quả"], ["không kê phiếu hiệu chỉnh", "tính cả dòng tiêu đề = 1"]),
        (["chuẩn hóa ngày tháng", "thứ tự đọc các tệp nguồn"], ["NGAY_SAI", "theo thứ tự tên tệp tăng dần"]),
    ],
    "d5": [(["nội dung thư trả lời ứng viên"], ["mã thư mới nhất của ứng viên", "DE_NGHI_DOI_LICH"])],
    "d6": [
        (["đơn đặt từ hôm trước xử lý thế nào"], ["DANG_DONG_GOI"]),
        (["khách yêu cầu nhiều việc trong một tin nhắn"], ["xét từng việc", "chỉ xử lý trên đúng đơn hàng khách nêu"]),
    ],
}


def gon(s):
    return " ".join(s.split()).replace("“", '"').replace("”", '"')


def khoa():
    k = os.environ.get("VNPTAI_API_KEY")
    return k or json.loads((GOC / "api-keys.json").read_text(encoding="utf-8"))["llmVirtualKey"]


class Env:
    """Môi trường giả trên máy: /app là bản chép các tệp mà Dockerfile đưa vào container."""

    def __init__(self, bai, app):
        self.app = app
        for a, b in re.findall(r"^COPY\s+(\S+)\s+/app/(\S*)", (bai / "environment" / "Dockerfile").read_text(encoding="utf-8"), re.M):
            shutil.copytree(bai / "environment" / a, app / b, dirs_exist_ok=True)

    async def upload_file(self, *a):
        pass

    async def exec(self, lenh, **kw):
        if "quet.py" not in lenh:
            return NS(return_code=0, stdout="", stderr="")
        r = subprocess.run([sys.executable, "-B", str(GOC / "kit/harness/bon_don_vi/quet.py"), str(self.app), "--nhu", "/app"], capture_output=True, encoding="utf-8")
        return NS(return_code=r.returncode, stdout=r.stdout, stderr=r.stderr)

    async def download_file(self, a, b):
        shutil.copy(self.app / a.removeprefix("/app/"), b)


class Pool(ModelPool):
    """Đếm thêm số ký tự đã gửi, để biết một token bằng mấy ký tự."""

    ky_tu = token = 0

    async def send(self, client, model, **kw):
        res = await super().send(client, model, **kw)
        if isinstance(c := kw["messages"][0]["content"], str):
            Pool.ky_tu += len(c)
            Pool.token += res.usage.prompt_tokens
        return res


class Log:
    def __init__(self):
        self.luot, self.vao, self.ra = 0, 0, 0

    def record_response(self, *, response, **kw):
        self.luot += 1
        self.vao += response.usage.prompt_tokens
        self.ra += response.usage.completion_tokens

    record_sub_call = record_response


khong_model = [0, 0]


async def mot_bai(ten, client):
    bai = next((GOC / "kit/tasks/examples").glob(ten + ".*"))
    de = (bai / "instruction.md").read_text(encoding="utf-8")
    log, pool = Log(), Pool([TEN + "v-flash", TEN + "v-swift"])
    chung = {"client": client, "pool": pool, "model": TEN + "v-flash", "trajectory": log}
    ra = [f"# {bai.name}"]
    with tempfile.TemporaryDirectory() as d:
        t0 = time.monotonic()
        mem = await mm.dung_memory(Env(bai, Path(d)), de, deadline=t0 + 150, **chung)
        dung_sec = time.monotonic() - t0
    dung_luot, dung_tok = log.luot, (log.vao, log.ra)
    buoc = gon("\n".join(m.nguyen_van for m in mem.muc.values() if m.loai not in ("boi_canh",)))
    het = gon("\n".join(m.nguyen_van for m in mem.muc.values()))
    sot = [c + ("" if gon(c) in het else "  (không có cả trong bối cảnh)") for c in PHAI_CO[ten] if gon(c) not in buoc]
    tat_ca = mm.uoc_token("\n\n".join(m.day_du() for m in mem.muc.values()))
    ra += ["## Map", mem.map(), "## Mọi mục"] + [f"{m.ten()}  -> {m.can_doc}\n    {m.nguyen_van[:300]!r}" for m in mem.muc.values()]
    goi_kq = []
    for nhu_cau, can in NHU_CAU[ten] + NHU_CAU_MOI.get(ten, []):
        t1 = time.monotonic()
        g = await mem.chon_goi(can_biet=nhu_cau, deadline=t1 + 40, **chung)
        thieu = [c for c in can if gon(c) not in gon(g.chu)]
        goi_kq.append((len(can), thieu, g.token, g.dung_model, g.vuot_tran, g.khong_thay))
        k = await mem.chon_goi(can_biet=nhu_cau)
        khong_model[0] += len(can)
        khong_model[1] += sum(gon(c) not in gon(k.chu) for c in can)
        ra += [f"## GÓI cho {nhu_cau}: {g.token} token, model={g.dung_model}, vượt={g.vuot_tran}, không thấy={g.khong_thay}, THIẾU={thieu}", g.chu]
    RA.mkdir(parents=True, exist_ok=True)
    (RA / f"{ten}.md").write_text("\n".join(ra), encoding="utf-8")
    print(f"\n{bai.name}: dựng {dung_sec:.0f} s, {dung_luot} lượt, token vào/ra {dung_tok[0]}/{dung_tok[1]}; {len(mem.muc)} mục, {len(mem.chua_phan_loai())} chưa phân loại; map ~{mm.uoc_token(mem.map())} token, mọi mục ~{tat_ca}")
    print(f"  quy định: {len(PHAI_CO[ten]) - len(sot)}/{len(PHAI_CO[ten])}" + "".join(f"\n    SÓT: {s}" for s in sot))
    for (nhu_cau, _), (n, thieu, tok, dm, vt, kt) in zip(NHU_CAU[ten] + NHU_CAU_MOI.get(ten, []), goi_kq):
        print(f"  gói ~{tok} token, đủ {n - len(thieu)}/{n}{', hỏi model' if dm else ''}{', VƯỢT TRẦN' if vt else ''}: {nhu_cau}" + (f"\n    THIẾU: {thieu}" if thieu else "") + (f"\n    không thấy: {kt}" if kt else ""))
    if pool.log:
        print("  cổng:", pool.log)
    return len(PHAI_CO[ten]), len(sot), sum(g[0] for g in goi_kq), sum(len(g[1]) for g in goi_kq), log.luot, log.vao, log.ra


async def main():
    chon = sys.argv[1:] or list(PHAI_CO)
    async with make_client(api_key=khoa(), base_url=os.environ.get("VNPTAI_BASE_URL", "https://api.genai.vnpt.vn/llm/v1")) as client:
        kq = [await mot_bai(t, client) for t in chon]
    a = [sum(x) for x in zip(*kq)]
    print(f"\nTỔNG: quy định {a[0] - a[1]}/{a[0]}, gói {a[2] - a[3]}/{a[2]}, {a[4]} lượt, token vào/ra {a[5]}/{a[6]}")
    print(f"Chỉ khớp từ khóa, không hỏi model: {khong_model[0] - khong_model[1]}/{khong_model[0]}; {Pool.ky_tu / Pool.token:.2f} ký tự/token")


if __name__ == "__main__":
    asyncio.run(main())
