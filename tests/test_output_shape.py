"""Kiểm mẫu đầu ra: đọc mẫu trong đề, báo thiếu trường, sai cặp status/reason_code, CSV sai tiêu đề hay trùng dòng."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit"))

from harness.output_shape import csv_problems, json_problems, templates  # noqa: E402
from harness.verify import shape_problems  # noqa: E402

KIT = Path(__file__).resolve().parents[1] / "kit"

INS_D6 = (KIT / "tasks/examples/d6.huy-doi-don.s0002/instruction.md").read_text(encoding="utf-8")
INS_CSV = """Ghi kết quả vào `/app/output/ket_qua.csv` (UTF-8):

```
Mã đề nghị,Quyết định,Số tiền duyệt,Mã lý do
```
"""
INS_NESTED = """Ghi `/app/output/answer.json`:

```json
{"da_duyet": ["PC-...."], "tu_choi": {"PC-....": "MA_LY_DO"}, "tong_tien_duyet": 0}
```
"""


def test_templates():
    t = templates(INS_D6)
    assert t["/app/output/answer.json"] == ("json", {"YC-...": {"status": "DONE", "reason_code": None}}), t
    assert templates(INS_CSV)["/app/output/ket_qua.csv"] == ("csv", ["Mã đề nghị", "Quyết định", "Số tiền duyệt", "Mã lý do"])
    # Mẫu có `<...>` và `"A" | "B"` vẫn đọc được.
    t = templates('Ghi `/app/output/a.json`:\n```json\n{"x": <số>, "y": "A" | "B", "z": ["<mã>", ...]}\n```\n')
    assert t["/app/output/a.json"] == ("json", {"x": None, "y": "A", "z": ["<mã>"]}), t
    print("PASS: templates")


def test_json():
    tpl = templates(INS_D6)["/app/output/answer.json"][1]
    good = {"YC-812": {"status": "DONE", "reason_code": None}, "YC-815": {"status": "REFUSED", "reason_code": "QUA_HAN"}}
    assert json_problems("a.json", good, tpl) == [], json_problems("a.json", good, tpl)
    bad = {"YC-812": {"status": "DONE", "reason_code": "X"}, "YC-815": {"status": "REFUSED", "reason_code": None}, "YC-820": {"status": "DONE"}}
    probs = json_problems("a.json", bad, tpl)
    assert any("YC-812" in p and "null" in p for p in probs), probs
    assert any("YC-815" in p and "thiếu reason_code" in p for p in probs), probs
    assert any("YC-820.reason_code" in p for p in probs), probs

    tpl2 = templates(INS_NESTED)["/app/output/answer.json"][1]
    assert json_problems("a.json", {"da_duyet": ["PC-1"], "tu_choi": {"PC-2": "QUA_HAN_MUC"}, "tong_tien_duyet": 5}, tpl2) == []
    probs = json_problems("a.json", {"da_duyet": ["PC-1"], "tu_choi": {"PC-1": "X", "PC-3": ""}}, tpl2)
    assert any("tong_tien_duyet" in p for p in probs), probs
    assert any("PC-1" in p and "tu_choi" in p for p in probs), probs
    assert any("tu_choi.PC-3" in p for p in probs), probs
    assert json_problems("a.json", {"da_duyet": "PC-1", "tu_choi": {}, "tong_tien_duyet": 0}, tpl2), "list expected"
    print("PASS: json")


def test_csv():
    header = templates(INS_CSV)["/app/output/ket_qua.csv"][1]
    ok = "\ufeffMã đề nghị,Quyết định,Số tiền duyệt,Mã lý do\nDN-1,DUYET,100,DUYET_DU\nDN-2,TU_CHOI,0,THIEU_NGHIEM_THU\n"
    assert csv_problems("k.csv", ok, header) == [], csv_problems("k.csv", ok, header)
    assert any("tiêu đề" in p for p in csv_problems("k.csv", "Ma,QD\nDN-1,DUYET\n", header))
    assert any("trùng hệt" in p for p in csv_problems("k.csv", ok + "DN-1,DUYET,100,DUYET_DU\n", header))
    assert any("số cột" in p for p in csv_problems("k.csv", ok + "DN-3,DUYET\n", header))
    probs = shape_problems(INS_CSV, {"/app/output/ket_qua.csv": "M\ufffd ngh\ufffd,x\n"}, set())
    assert probs and "UTF-8" in probs[0], probs
    print("PASS: csv")


def test_public_templates_parse():
    """Mỗi dạng bài public có khối mẫu JSON thì phải đọc được, để không bỏ sót kiểm tra."""
    missed = []
    for ins in sorted((KIT / "tasks/public").glob("*/instruction.md")):
        text = ins.read_text(encoding="utf-8")
        if "```json" in text and not any(k == "json" for k, _ in templates(text).values()):
            missed.append(ins.parent.name)
    assert not missed, missed
    print("PASS: public_templates_parse")


if __name__ == "__main__":
    test_templates()
    test_json()
    test_csv()
    test_public_templates_parse()
    print(json.dumps({"ok": True}))
