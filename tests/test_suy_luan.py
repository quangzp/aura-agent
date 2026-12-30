"""Đơn vị suy luận: mức, lời nhắc, bổ sung dữ liệu thiếu, model làm thay. Không gọi gateway thật."""
import asyncio, json, sys, time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit"))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

import httpx, openai
from harness.bon_don_vi import memory as mm, suy_luan as sl
from harness.bon_don_vi.plan import Buoc, Plan
from harness.llm import ModelPool

TOT = {"quyet_dinh": ["đơn A duyệt (#Q01)"], "viec_lam": ["đọc tệp", "ghi tệp"], "can_cu": ["#Q01"]}


class Gia:
    def __init__(self, *tra):
        self.tra, self.kw = list(tra), []
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kw):
        self.kw.append(kw)
        x = self.tra.pop(0)
        if isinstance(x, Exception):
            raise x
        return NS(id="r", usage=None, choices=[NS(finish_reason="length" if x == "bị cắt" else "stop", message=NS(content=x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)))])

    @property
    def nhac(self):
        return [k["messages"][0]["content"] for k in self.kw]


def mau(lon=False):
    mem = mm.Memory()
    n = mem.them_nguon("quy_che.pdf", "pdf")
    mem.them_muc("quy_dinh", n.ma, "điều kiện duyệt", "QUY ĐỊNH DUYỆT {ngoặc nhọn}")
    mem.them_muc("ngoai_le", n.ma, "khách nội bộ", "NGOẠI LỆ NỘI BỘ")
    if lon:
        mem.them_muc("du_lieu", n.ma, "bảng", "An " * 25000)
    mem.them_ket_qua("B1", "danh sách đơn", "KẾT QUẢ B1")
    mem.them_ket_qua("B9", "việc khác", "KẾT QUẢ B9")
    b = [Buoc("B1", "đọc", "doc"), Buoc("B2", "tính", "tinh", ["B1"]), Buoc("B3", "Xét đơn", "tinh", ["B2"], can_du_lieu=["#Q01"], muc_suy_luan="thap", tep=["/tmp/a.json"], so_muc=3)]
    return mem, Plan(b), b[2]


def giai(gia, mem, plan, buoc, pool=("x/v-pro",), **kw):
    return asyncio.run(sl.giai_buoc(mem, plan, buoc, client=gia, pool=ModelPool(list(pool)), model="x/v-pro", model_chon="x/v-flash", deadline=time.monotonic() + 20, **kw))


def test_muc():
    for muc, mong in (("tat", None), ("thap", "low"), ("vua", "medium")):
        gia = Gia(TOT)
        assert giai(gia, *mau(), muc=muc).muc == muc
        assert gia.kw[0].get("reasoning_effort") == mong
    gia = Gia()
    assert giai(gia, *mau(), muc="bo_qua") is None and not gia.kw
    assert [sl.tang_muc(m) for m in ("bo_qua", "tat", "thap", "vua")] == ["thap", "thap", "vua", "vua"]


def test_nhac():
    gia = Gia(TOT)
    cd = giai(gia, *mau(), moi_truong="có python")
    n = gia.nhac[0]
    # Bước, dữ liệu, kết quả bước trước kể cả gián tiếp; lời nhắc giữ nguyên dấu ngoặc của mẫu JSON.
    assert "Xét đơn" in n and "/tmp/a.json (3 mục)" in n and "{ngoặc nhọn}" in n and "KẾT QUẢ B1" in n and "có python" in n and '{"quyet_dinh"' in n
    assert "Đã quyết" in cd.chu() and "2. ghi tệp" in cd.chu() and "Chỗ dễ sai" not in cd.chu()
    mem, plan, buoc = mau(lon=True)
    assert sl.ma_can(mem, plan, buoc) == ["#Q01", "#K01"]


def test_model_lam_thay():
    # v-pro hết hạn mức: v-swift làm thay với cách bật suy luận riêng của nó, không gửi reasoning_effort.
    het = openai.RateLimitError("hết", response=httpx.Response(429, request=httpx.Request("POST", "http://x")), body=None)
    gia = Gia(het, TOT)
    assert giai(gia, *mau(), pool=("x/v-pro", "x/v-swift"))
    assert gia.kw[1]["model"] == "x/v-swift" and "reasoning_effort" not in gia.kw[1] and gia.kw[1]["extra_body"]["chat_template_kwargs"]["enable_thinking"]


def test_tra_loi_hong():
    assert giai(Gia("hỏng", "hỏng"), *mau()) is None
    # Bị cắt vì nghĩ quá dài: không gọi lại y hệt, hạ một mức; không hạ về không suy luận.
    gia = Gia("bị cắt", TOT)
    assert giai(gia, *mau(), muc="vua").muc == "thap" and [k["reasoning_effort"] for k in gia.kw] == ["medium", "low"]
    assert giai(Gia("bị cắt"), *mau(), muc="thap") is None
    assert giai(Gia({"viec_lam": []}), *mau()) is None
    cd = giai(Gia({"viec_lam": "một việc", "quyet_dinh": [{"don": "A"}, None, " "], "kiem": 5}), *mau())
    assert cd.viec_lam == ["một việc"] and cd.quyet_dinh == ['{"don": "A"}'] and cd.kiem == []


def test_bo_sung_khi_thieu():
    # Memory lớn, gói thiếu ngoại lệ: bổ sung và hỏi lại đúng một lần, dù lần sau vẫn kêu thiếu.
    gia = Gia({**TOT, "thieu": ["khách nội bộ"]}, {**TOT, "viec_lam": ["mới"], "thieu": ["thứ khác"]})
    cd = giai(gia, *mau(lon=True))
    assert len(gia.kw) == 2 and "NGOẠI LỆ NỘI BỘ" not in gia.nhac[0] and "NGOẠI LỆ NỘI BỘ" in gia.nhac[1] and "QUY ĐỊNH DUYỆT" in gia.nhac[1]
    assert cd.viec_lam == ["mới"] and "thứ khác" in cd.chu()
    # Memory nhỏ đã đưa hết thì hỏi lại vô ích.
    gia = Gia({**TOT, "thieu": ["gì đó"]})
    assert giai(gia, *mau()).thieu == ["gì đó"] and len(gia.kw) == 1


def test_phan_tich():
    mem, plan, buoc = mau()
    gia = Gia(TOT)
    cd = asyncio.run(sl.phan_tich(mem, plan, buoc, chi_dan=sl.ChiDan([], ["việc cũ"]), su_viec="nút không bấm được", muc="thap", client=gia, pool=ModelPool(["x/v-pro"]), model="x/v-pro", model_chon="x/v-flash", deadline=time.monotonic() + 20))
    assert cd.muc == "vua" and gia.kw[0]["reasoning_effort"] == "medium" and "việc cũ" in gia.nhac[0] and "nút không bấm được" in gia.nhac[0]


for ten, f in list(globals().items()):
    if ten.startswith("test_"):
        f()
        print("ok", ten)
