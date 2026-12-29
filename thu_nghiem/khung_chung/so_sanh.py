"""So ba cách làm trên các đề lạ: tự viết code, viết code sau khi kê từng vế, điền khung. python3 so_sanh.py CÁCH LẦN MODEL TỆP_RA

Mỗi đề: gọi một lần; lỗi chạy hoặc phép soát thấy chỗ bỏ quên thì được sửa thêm tối đa hai lần. Ghi cả kết quả trước và sau khi soát.
Cần VNPTAI_API_KEY. Code do model viết chạy không mạng, không quyền, trong tiến trình riêng. Gặp 429 bốn lần liền thì dừng để nhường key.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

import de_la
import khung

KHUNG = (Path(__file__).parent / "huong_dan.md").read_text(encoding="utf-8")
CODE = """Viết hàm Python `def lam(dl)`: `dl` là dict {tên bảng: list dict} đủ mọi dòng, trả về kết quả đề đòi. Điều phải đọc hiểu từ lời văn thì bạn đọc rồi ghi sẵn vào hằng số kèm mã, đừng tách chữ bằng regex. Chỉ dùng thư viện chuẩn, không đọc ghi tệp, không in."""
KE = """
Trước khối code, kê từng vế của quy định, kể cả phần trong ngoặc, phần "trừ", "riêng", "nếu", mỗi vế một dòng ngắn: vế đó | bảng, cột và đúng những giá trị nào để nhận ra | áp cho nhóm nào. Cột có nhiều giá trị chữ thì xếp từng giá trị vào nhóm. Rồi viết code đủ mọi vế đã kê."""
CHAY = """import json,sys
v=json.load(sys.stdin); g={}
exec(compile(v["code"],"lam.py","exec"),g)
print("\\n@@"+json.dumps(g["lam"](v["dl"]),ensure_ascii=False,default=str))"""


def chay(vao, ma=CHAY):
    lenh = ["unshare", "-n", "setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", "--no-new-privs", "/usr/bin/python3", "-I", "-c", ma]
    try:
        p = subprocess.run(lenh, input=json.dumps(vao), capture_output=True, text=True, timeout=20, cwd="/", env={"PATH": "/usr/bin:/bin"})
    except subprocess.TimeoutExpired:
        return None, "chạy quá 20 giây"
    if "\n@@" not in p.stdout:
        return None, "\n".join(p.stderr.strip().splitlines()[-4:]) or "không có kết quả"
    return json.loads(p.stdout.rsplit("\n@@", 1)[1]), ""


def khoi(chu):
    k = re.findall(r"```(?:python|json)?\s*\n(.*?)```", chu, re.S)
    return max(k, key=len) if k else chu


def ap(cach, chu, d):
    """(kết quả, lỗi, các chỗ nên xem lại)"""
    if cach.startswith("code"):
        kq, loi = chay({"code": khoi(chu), "dl": d["dl"]})
        return kq, loi, [] if loi else khung.bo_quen(d["dl"], d["de"], [a or b for a, b in re.findall(r'"([^"\n]*)"|\'([^\'\n]*)\'', khoi(chu))], khoi(chu))
    try:
        k = json.loads(khoi(chu))
    except ValueError as e:
        return None, f"JSON hỏng: {e}", []
    kq, loi = chay({"khung": k, "dl": d["dl"], "de": d["de"]}, (Path(__file__).parent / "khung.py").read_text(encoding="utf-8"))
    return (None, loi, []) if loi else (kq[0], kq[1] or "", kq[2])


def main():
    cach, lan, model, tep = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    may, lien = httpx.Client(timeout=180), 0

    def hoi(tin):
        nonlocal lien
        while True:
            r = may.post("https://api.genai.vnpt.vn/llm/v1/chat/completions", headers={"Authorization": "Bearer " + os.environ["VNPTAI_API_KEY"]}, json={"model": "vnptai-hackathon-2026/" + model, "temperature": 0.2, "max_tokens": 6000, "messages": tin})
            if r.status_code == 429:
                lien += 1
                if lien >= 4:
                    sys.exit("429 bốn lần liền, dừng")
                time.sleep(62 - time.time() % 60)
                continue
            r.raise_for_status()
            lien = 0
            time.sleep(4)
            return r.json()["choices"][0]["message"]["content"] or "", r.json()["usage"]["completion_tokens"]

    dau = {"khung": KHUNG, "code": CODE, "code_ke": CODE + KE}[cach]
    xong = {(d["cach"], d["model"], d["de"], d["lan"]) for d in map(json.loads, open(tep, encoding="utf-8"))} if os.path.exists(tep) else set()
    for i in range(lan):
        for ten, d in de_la.DE.items():
            if (cach, model, ten, i) in xong:
                continue
            dung = json.loads(json.dumps(d["dung"], ensure_ascii=False, default=str))
            tin = [{"role": "user", "content": f"{dau}\n\n## Đề\n{d['de']}\n\n## Dữ liệu\n{de_la.mo_ta(d)}"}]
            ls, tk = [], 0
            for _ in range(3):
                chu, n = hoi(tin)
                tk += n
                kq, loi, xem = ap(cach, chu, d)
                ls.append({"dung": kq == dung, "loi": loi, "xem": xem, "chu": chu, "kq": kq})
                nhac = f"Chạy lỗi: {loi}. Sửa rồi trả lại toàn bộ." if loi else "Chạy được, nhưng xem lại: " + "; ".join(map(str, xem)) + ". Chỗ nào đúng là không cần thì giữ nguyên. Trả lại toàn bộ." if xem and not any(x["xem"] for x in ls[:-1]) else ""
                if not nhac:
                    break
                tin = [tin[0], {"role": "assistant", "content": chu}, {"role": "user", "content": nhac}]
            with open(tep, "a", encoding="utf-8") as f:
                f.write(json.dumps({"cach": cach, "model": model, "de": ten, "lan": i, "luot": ls, "token": tk}, ensure_ascii=False) + "\n")
            print(cach, ten, [("Đ" if x["dung"] else "LỖI" if x["loi"] else "S") + ("!" if x["xem"] else "") for x in ls], tk, flush=True)


if __name__ == "__main__":
    main()
