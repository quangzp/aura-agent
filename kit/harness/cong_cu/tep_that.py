"""Soát tệp kết quả có đúng loại như phần đuôi không: `tep_that.py TỆP...` in mỗi tệp giả một dòng CHƯA ĐẠT.

Model bị nhắc "chưa ghi tệp" mà không tìm thấy bản gốc thì hay ghi đại vài chữ vào tệp .pdf cho qua.
"""
import os
import sys

DAU = {".pdf": (b"%PDF",), ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",), ".gz": (b"\x1f\x8b",),
       **dict.fromkeys((".xlsx", ".xlsm", ".docx", ".pptx", ".zip"), (b"PK\x03\x04", b"PK\x05\x06"))}


def tep_gia(tep):
    dau = DAU.get(os.path.splitext(tep)[1].lower())
    if not dau or not os.path.isfile(tep):
        return False
    with open(tep, "rb") as f:
        dau_tep = f.read(1024)  # %PDF có thể đứng sau vài byte lạ
    return not any(d in dau_tep for d in dau)


def main():
    for goc in sys.argv[1:]:
        ds = [os.path.join(d, f) for d, _, fs in os.walk(goc) for f in fs] if os.path.isdir(goc) else [goc]
        for p in sorted(ds):
            if tep_gia(p):
                print(f"CHƯA ĐẠT: {p} không phải tệp {os.path.splitext(p)[1]} thật. Phải chép từ bản gốc có thật (xem danh sách tệp) hoặc tạo bằng thư viện; không tìm thấy bản gốc thì raise, không ghi tệp thay thế.")


if __name__ == "__main__":
    main()
