#!/usr/bin/env python3
"""Gửi MỘT biểu mẫu hoặc một lời gọi API, tự gửi cookie trong /app/.session.

Biểu mẫu:  python3 gui.py URL_TRANG --form ACTION 'tên=giá trị' ...
           URL_TRANG là trang có biểu mẫu. Ô không nêu thì giữ giá trị đang có trên trang, kể cả ô ẩn.
API JSON:  python3 gui.py --api URL_API 'tên=chuỗi' 'tên:=JSON' ...      (--pt PUT nếu không phải POST)
Xác nhận:  python3 gui.py --tiep      gửi biểu mẫu trên trang mà lần gửi ngay trước trả về.
Nhiều mục: python3 gui.py --loat VIEC.json      tệp là list {"url": trang có biểu mẫu, "form": ACTION, "o": {"tên": "giá trị"}}, hoặc
           {"api": URL_API, "o": {...}}; gửi lần lượt, tự bấm qua trang hỏi xác nhận khi trang chỉ nhắc lại đúng các giá trị vừa gửi.
Giá trị dài hoặc nhiều dòng: 'tên=@/tmp/tep.txt'. Bị chặn mà vẫn chắc chắn muốn gửi: thêm --ep."""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse as up
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trang

SO = os.path.join(trang.LUU, "da_gui.json")
SO_VIEC = os.path.join(trang.LUU, "so_thao_tac.jsonl")  # mọi lần gửi đã được nhận, để đối chiếu cuối bài
TRANG_TIEP = os.path.join(trang.LUU, "trang_tiep.json")
MAX_KQ = 1500
TAI_TEP = "tự điền, file"  # trang.py ghi kiểu ô như vậy cho <input type=file>


class Chan(Exception):
    """Chưa gửi gì lên máy chủ."""


def doc_tham_so(argv):
    co, tu_do, cap = {"--ep": False, "--api": False, "--tiep": False, "--pt": "POST", "--form": None}, [], []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--ep", "--api", "--tiep"):
            co[a] = True
        elif a in ("--pt", "--form"):
            i += 1
            if i >= len(argv):
                raise Chan(f"thiếu giá trị sau {a}")
            co[a] = argv[i]
        elif a.startswith(("http://", "https://")) and not tu_do:
            tu_do.append(a)
        elif "=" in a:
            cap.append(a)
        else:
            raise Chan(f"không hiểu tham số {a!r}; mỗi trường viết dạng 'tên=giá trị'")
        i += 1
    if co["--tiep"] and (tu_do or co["--api"]):
        raise Chan("--tiep không đi cùng URL hay --api: nó gửi biểu mẫu trên trang vừa nhận")
    if not tu_do and not co["--tiep"]:
        raise Chan("thiếu URL.\n" + __doc__)
    return co, tu_do[0] if tu_do else "", [doc_cap(c, co) for c in cap]


def doc_cap(chu, co):
    ten, gt = chu.split("=", 1)
    if ten.endswith(":"):
        if not co["--api"]:
            raise Chan(f"{ten}= chỉ dùng với --api; biểu mẫu thì viết 'tên=giá trị'")
        try:
            return ten[:-1], json.loads(gt)
        except ValueError as e:
            raise Chan(f"giá trị của {ten[:-1]} không phải JSON hợp lệ: {e}") from None
    if gt.startswith("@/"):
        try:
            with open(gt[1:], encoding="utf-8") as f:
                return ten, f.read().removesuffix("\n")
        except OSError as e:
            raise Chan(f"không đọc được tệp cho {ten}: {e}") from None
    if "\\n" in gt and not co["--ep"]:
        raise Chan(f"giá trị của {ten} có \\n viết thành hai ký tự, sẽ không xuống dòng. Ghi nội dung ra tệp rồi dùng '{ten}=@/tmp/tep.txt'")
    return ten, gt


def chon_form(url, t, action, cho, ep):
    """Vị trí biểu mẫu cần gửi; có nhiều cái khớp thì không tự chọn."""
    ds = [i for i, f in enumerate(t.form) if f[0] == "POST"]
    if not ds:
        raise Chan("trang này không có biểu mẫu POST. Đưa URL của trang có biểu mẫu; nếu đây là địa chỉ API thì thêm --api")
    ke = "\nCác biểu mẫu trên trang:\n" + "\n".join(
        f"--form '{t.form[i][1] or '.'}': " + ", ".join(f"{n}={v!r}" if k == "ẩn" else n for n, v, k in t.form[i][2][:12]) for i in ds[:15])
    if action is None:
        if len(ds) > 1:
            raise Chan("trang có nhiều biểu mẫu, thêm --form để chọn." + ke)
    else:
        dich = up.urljoin(url, "" if action == "." else action)
        ds = [i for i in ds if up.urljoin(url, t.form[i][1]) == dich]
        if not ds:
            raise Chan(f"không có biểu mẫu nào gửi tới {action!r}." + ke)
    if len(ds) > 1:
        # Bảng có một biểu mẫu cho mỗi dòng: phân biệt bằng giá trị ô ẩn được nêu.
        khop = [i for i in ds if all(cho[n] == [v] for n, v, k in t.form[i][2] if k == "ẩn" and n in cho)
                and any(k == "ẩn" and n in cho for n, _, k in t.form[i][2])]
        if len(khop) != 1:
            raise Chan("nhiều biểu mẫu cùng gửi tới địa chỉ này; nêu thêm ô ẩn để chỉ rõ mục nào, ví dụ 'ma=...'." + ke)
        ds = khop
    return ds[0]


def thieu_o(t, cho):
    """Không biểu mẫu POST nào có đủ các ô được nêu."""
    ds = [{n for n, _, _ in f[2]} for f in t.form if f[0] == "POST"]
    return bool(ds) and bool(cho) and not any(set(cho) <= o for o in ds)


def dien_form(t, i, cho, ep):
    """Danh sách (tên, giá trị) gửi đi như khi bấm nút trên trình duyệt."""
    o = t.form[i][2]
    ten_co = list(dict.fromkeys(n for n, _, k in o if n and k != "bị khóa"))
    if not ep:
        if la := [n for n in cho if n not in ten_co]:
            raise Chan(f"biểu mẫu không có ô {', '.join(la)}. Các ô có: {', '.join(ten_co[:20])}" + (f"... còn {len(ten_co) - 20} ô; cuối cùng: {', '.join(ten_co[-3:])}. Bảng có thể chỉ hiện một phần: mở trang có lọc theo mã rồi gửi từ đó" if len(ten_co) > 23 else ""))
        for n, v, k in o:
            if n in cho and k in ("ẩn", "chỉ đọc") and cho[n] != [v]:
                raise Chan(f"ô {k} {n} đang là {v!r}, không phải {cho[n][0]!r}: có thể bạn đang ở nhầm trang")
            if n in cho and k == TAI_TEP:
                raise Chan(f"ô {n} là ô tải tệp lên, script này không gửi được tệp")
            chon = t.chon.get((i, n))
            if n in cho and chon and (sai := [x for x in cho[n] if x not in chon]):
                raise Chan(f"ô {n} không có lựa chọn {sai[0]!r}. Các lựa chọn: {', '.join(chon)}")
    nut = [(n, v) for n, v, k in o if k == "nút" and n]
    if nut and not any(n in cho for n, _ in nut):
        if len(nut) > 1:
            raise Chan("biểu mẫu có nhiều nút, nêu rõ nút nào: " + "; ".join(f"'{n}={v}'" for n, v in nut))
        cho = {**cho, nut[0][0]: [nut[0][1]]}
    gui, xong = [], set()
    for n, v, k in o:
        if not n or k == "bị khóa":
            continue
        if n in cho:
            if n not in xong:
                xong.add(n)
                gui += [(n, x) for x in cho[n]]
        elif k != "nút" and k not in ("checkbox", "radio", TAI_TEP):
            gui.append((n, v))
    return gui + [(n, x) for n, ds in cho.items() if n not in xong for x in ds]


def da_gui():
    try:
        with open(SO, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def gui(url, pt, than, kieu):
    dau = {"Content-Type": kieu, "Accept": "application/json" if "json" in kieu else "text/html,*/*"}
    if trang.cookie():
        dau["Cookie"] = trang.cookie()
    req = urllib.request.Request(url, data=than, headers=dau, method=pt)
    try:
        res = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        res = e
    with res:
        return res.code, res.geturl(), res.headers.get_content_type(), res.read()


def lay_trang_tiep():
    """Trang nhận được ở lần gửi ngay trước; chỉ dùng được một lần."""
    try:
        with open(TRANG_TIEP, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
    finally:
        if os.path.exists(TRANG_TIEP):
            os.remove(TRANG_TIEP)


def can_xac_nhan(sau, that, dich, gt):
    """Trang trả về có biểu mẫu mang lại đúng những gì vừa gửi trong ô ẩn, cộng thêm ô mới hoặc nơi gửi khác."""
    for loai, action, o in sau.form:
        an = [(n, v.replace("\r\n", "\n")) for n, v, k in o if k == "ẩn"]
        if loai == "POST" and gt and all((n, v.replace("\r\n", "\n")) in an for n, v in gt) and (len(an) > len(gt) or up.urljoin(that, action) != dich):
            return True
    return False


def dong_chu(t):
    return [m if isinstance(m, str) else " | ".join(h) for m in t.muc for h in ([None] if isinstance(m, str) else trang.cac_hang(m))]


def ghi_so_viec(dich, cap, hien):
    with open(SO_VIEC, "a", encoding="utf-8") as f:
        f.write(json.dumps({"luc": time.strftime("%H:%M:%S"), "toi": dich, "o": dict(cap) if cap else hien[:600]}, ensure_ascii=False) + "\n")


def gui_loat(tep):
    """Gửi từng mục trong tệp. Một mục hỏng không chặn mục khác, nhưng hỏng liền ba mục thì dừng vì thường là sai chung một chỗ."""
    try:
        with open(tep, encoding="utf-8") as f:
            ds = json.load(f)
        assert isinstance(ds, list) and ds and all(isinstance(x, dict) and isinstance(x.get("o", {}), dict) and (x.get("url") or x.get("api")) for x in ds)
    except (OSError, ValueError, AssertionError) as e:
        raise Chan(f"tệp {tep} phải là list không rỗng gồm {{'url', 'form', 'o'}} hoặc {{'api', 'o'}} ({type(e).__name__}: {e})") from None
    hong, lien = [], 0
    for k, x in enumerate(ds, 1):
        print(f"--- {k}/{len(ds)}")
        try:
            co = {"--ep": False, "--api": bool(x.get("api")), "--tiep": False, "--pt": x.get("pt") or "POST", "--form": x.get("form")}
            if co["--api"]:
                cap = list(x.get("o", {}).items())
            else:
                cap = [(n, str(v)) for n, g in x.get("o", {}).items() for v in (g if isinstance(g, list) else ["" if g is None else g])]
            ma, tiep = mot(co, x.get("api") or x["url"], cap)
            if not ma and tiep:
                ma, tiep = mot({"--ep": False, "--api": False, "--tiep": True, "--pt": "POST", "--form": None}, "", [], cap)
            loi = "chưa được nhận" if ma else "còn hỏi thêm một trang nữa, mở lại trang của mục này" if tiep else ""
        except Chan as e:
            loi = str(e)
            print(f"CHƯA GỬI: {loi}")
        lien = lien + 1 if loi else 0
        if loi:
            hong.append(k)
        if lien == 3:
            print(f"DỪNG vì hỏng liền 3 mục; chưa làm từ mục {k + 1}." if k < len(ds) else "")
            hong += range(k + 1, len(ds) + 1)
            break
    print(f"=== Xong {len(ds) - len(hong)}/{len(ds)} mục." + (f" CHƯA XONG các mục: {', '.join(map(str, hong))}. Sửa rồi chạy lại chỉ với các mục đó." if hong else " Mở lại một trang để chắc là đã đổi đúng."))
    return int(bool(hong))


def main():
    a = sys.argv[1:]
    os.makedirs(trang.LUU, exist_ok=True)
    if "--loat" in a:
        if len(a) != 2 or a[0] != "--loat":
            raise Chan("viết đúng: gui.py --loat /tmp/viec.json")
        return gui_loat(a[1])
    return mot(*doc_tham_so(a))[0]


def mot(co, url, cap, cap_goc=None):
    """Gửi một lần. Trả về (mã lỗi, trang có hỏi xác nhận không)."""
    truoc, that, gt = [], url, []
    tiep = lay_trang_tiep()
    if co["--api"]:
        than_goc = dict(cap)
        if len(than_goc) != len(cap):
            raise Chan("có trường bị nêu hai lần; danh sách thì viết 'tên:=[...]'")
        dich, than, kieu = url, json.dumps(than_goc, ensure_ascii=False).encode(), "application/json"
        hien = than.decode()
    else:
        cho = {}
        for n, v in cap:
            cho.setdefault(n, []).append(v)
        if co["--tiep"]:
            if not tiep:
                raise Chan("không có trang nào đang chờ gửi tiếp. Mở lại trang của mục đó xem đang ở trạng thái nào")
            ma, that, loai, data = 200, tiep["url"], "text/html", tiep["html"].encode()
        else:
            ma, that, loai, data = trang.tai(url)
        if ma >= 400 or "html" not in loai:
            raise Chan(f"mở {url} được HTTP {ma} ({loai}), không phải trang có biểu mẫu. Đưa URL của trang chứa biểu mẫu, hoặc thêm --api nếu là địa chỉ API")
        t = trang.phan_tich(data)
        truoc = dong_chu(t)
        if not co["--tiep"] and not co["--ep"] and thieu_o(t, cho):
            # Bảng nhiều trang: dòng cần sửa nằm ở trang khác thì tự sang đúng trang đó.
            for u in trang.trang_khac(that, t):
                ma2, that2, loai2, data2 = trang.tai(u)
                if ma2 < 400 and "html" in loai2 and not thieu_o(t2 := trang.phan_tich(data2), cho):
                    that, t = that2, t2
                    print(f"Ô cần điền nằm ở trang {that}")
                    break
        truoc = dong_chu(t)
        i = chon_form(that, t, co["--form"], cho, co["--ep"])
        gt = dien_form(t, i, cho, co["--ep"])
        dich, kieu = up.urljoin(that, t.form[i][1]), "application/x-www-form-urlencoded"
        than = up.urlencode([(n, v.replace("\r\n", "\n").replace("\n", "\r\n")) for n, v in gt]).encode()
        trong = [n for n, v in gt if v == ""]
        hien = "; ".join(f"{n}={v if len(v) < 80 else v[:77] + '...'!r}" for n, v in gt[:25]) + (f"; ... tổng {len(gt)} ô" if len(gt) > 25 else "")
        if trong:
            hien += f"\nÔ để trống: {', '.join(trong[:15])}"
    # Mã chống giả mạo trong ô ẩn đổi sau mỗi lần mở trang, nên chỉ so trang, nơi gửi và những gì người gọi nêu.
    dau_van = hashlib.sha256(json.dumps([co["--pt"], that, dich, sorted(cap, key=str), hien if co["--tiep"] or not cap else ""], ensure_ascii=False).encode()).hexdigest()[:16]
    so = da_gui()
    if dau_van in so and not co["--ep"]:
        raise Chan(f"đã gửi y hệt lúc {so[dau_van]}. Mở lại trang xem mục này đã đổi chưa; chỉ khi chắc chắn cần gửi lần nữa mới thêm --ep")
    so[dau_van] = time.strftime("%H:%M:%S")
    with open(SO, "w", encoding="utf-8") as f:
        json.dump(so, f)
    print(f"Gửi {co['--pt']} {dich}\n{hien}")
    try:
        ma, that, loai, data = gui(dich, co["--pt"], than, kieu)
    except Exception as e:
        print(f"KHÔNG RÕ máy chủ đã nhận hay chưa ({type(e).__name__}: {e}). Mở lại trang xem trước, đừng gửi lại ngay.")
        ghi_so_viec(dich, cap or cap_goc, f"KHÔNG RÕ đã nhận chưa: {hien}")
        return 1, False
    if ma >= 400:
        so.pop(dau_van)
    print(f"=== Máy chủ trả về HTTP {ma}" + (f", chuyển tới {that}" if that != dich else ""))
    chu, cho_tiep, xac_nhan = data.decode("utf-8", "replace"), False, False
    if "html" in loai:
        sau = trang.phan_tich(data)
        moi = [d for d in dong_chu(sau) if d not in truoc]
        chu = (f"# {sau.tieu_de.strip()}\n" if sau.tieu_de.strip() else "") + ("Phần khác so với trước khi gửi:\n" + "\n".join(moi) if moi else "Chữ trên trang không khác trước khi gửi.")
        if ma < 400 and that == dich and any(f[0] == "POST" for f in sau.form):
            cho_tiep, xac_nhan = True, can_xac_nhan(sau, that, dich, gt)
            with open(TRANG_TIEP, "w", encoding="utf-8") as f:
                json.dump({"url": that, "html": data.decode("utf-8", "replace")}, f)
    print(chu[:MAX_KQ] + (" ..." if len(chu) > MAX_KQ else ""))
    if xac_nhan:
        so.pop(dau_van)
    if ma >= 400:
        print("Chưa nhận: đọc lỗi ở trên rồi sửa đúng chỗ đó.")
    elif xac_nhan:
        print("CHƯA XONG: trang hỏi xác nhận. Đúng mục và đúng giá trị thì chạy ngay: python3 /tmp/cong_cu/gui.py --tiep")
    elif cho_tiep:
        print("Trang trả về còn biểu mẫu. Nếu đó là bước tiếp theo thì chạy: python3 /tmp/cong_cu/gui.py --tiep 'tên=giá trị'; nếu không thì mở lại trang của mục này để chắc là đã đổi đúng.")
    else:
        print("Mở lại trang của mục này để chắc là đã đổi đúng.")
    if ma >= 400 or xac_nhan:
        with open(SO, "w", encoding="utf-8") as f:
            json.dump(so, f)
    else:
        ghi_so_viec(dich, cap or cap_goc, hien)
    return int(ma >= 400), xac_nhan


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Chan as e:
        sys.exit(f"CHƯA GỬI: {e}")
