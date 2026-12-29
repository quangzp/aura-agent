"""Cổng model lỗi: chờ, đổi model, và giữ kết quả đã làm. Dùng cổng giả, không gọi mạng."""
import asyncio, json, os, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kit"))
sys.dont_write_bytecode = True
os.environ["VNPTAI_API_KEY"] = "test-key"
# Thứ tự của vòng 2, khác tệp cấu hình của đội.
os.environ["VNPTAI_MODELS"] = "t/v-flash,t/v-swift,t/v-pro"

import httpx
import openai
from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext
from harness import agent, documents, llm, trajectory

REQ = httpx.Request("POST", "http://x")


def status(code, headers=None, err="e"):
    cls = {429: openai.RateLimitError, 403: openai.PermissionDeniedError, 400: openai.BadRequestError}.get(code, openai.InternalServerError)
    return cls("lỗi", response=httpx.Response(code, headers=headers, request=REQ), body={"error": {"code": err}})


def reply(name="finish", args='{"summary": "x"}'):
    call = SimpleNamespace(id="c", function=SimpleNamespace(name=name, arguments=args))
    msg = SimpleNamespace(content="chữ", tool_calls=[call])
    return SimpleNamespace(id="r", choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")], usage=None)


class Client:
    """Cổng giả: `answer(model, lượt)` trả phản hồi hoặc ngoại lệ."""

    def __init__(self, answer):
        self.answer, self.models, self.timeouts = answer, [], []
        self.chat = SimpleNamespace(completions=self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return None

    async def create(self, *, model, timeout, **kw):
        self.models.append(model)
        self.timeouts.append(timeout)
        out = self.answer(model, len(self.models))
        if asyncio.iscoroutine(out):
            out = await out
        if isinstance(out, Exception):
            raise out
        return out


def call(client, *, model="a", others=("b", "c"), sec=30.0, **kw):
    pool = llm.ModelPool([model, *others])
    return asyncio.run(llm.create_completion(client, model=model, messages=[{"role": "user", "content": "x"}], tools=[], deadline=time.monotonic() + sec, pool=pool, **kw))


def test_switch_and_wait():
    c = Client(lambda m, _n: status(500) if m == "a" else reply())
    assert call(c)[1] == "b" and c.models == ["a", "a", "b"]

    c = Client(lambda m, _n: openai.APITimeoutError(REQ) if m == "a" else reply())
    assert call(c)[1] == "b" and c.models == ["a", "b"]

    # Cả ba model cùng hỏng lâu hơn bảng thời gian chờ, rồi hồi lại.
    c = Client(lambda _m, n: status(503) if n <= 12 else reply())
    call(c)
    assert len(c.models) == 13 and set(c.models) == {"a", "b", "c"}

    c = Client(lambda m, _n: status(403) if m == "a" else reply())
    assert call(c)[1] == "b" and c.models == ["a", "b"]
    c = Client(lambda _m, _n: status(400, err="IDG-00000418"))
    try:
        call(c)
        raise SystemExit("phải báo lỗi khi mọi model đều bị từ chối")
    except openai.BadRequestError:
        assert c.models == ["a", "b", "c"]
    print("PASS: switch_and_wait")


def test_pool():
    pool = llm.ModelPool(["a", "b"])
    pool.failed("a", status(500))
    assert pool.pick("a") == "a"
    pool.succeeded("a")
    pool.failed("a", status(500))
    assert pool.pick("a") == "a", "lần lỗi trước lượt thành công không được cộng dồn"
    pool.failed("a", status(500))
    assert pool.pick("a") == "b"
    time.sleep(0.05)
    pool.failed("b", openai.APITimeoutError(REQ))
    assert pool.pick("b") == "a", "mọi model đều nghỉ thì lấy model hết nghỉ sớm nhất"
    print("PASS: pool")


def test_delays():
    assert llm.retry_delay(status(429, {"retry-after": "7"}), 0) == 7.0
    assert llm.retry_delay(status(429, {"retry-after": "900"}), 0) == 60.0
    assert 8 <= llm.retry_delay(status(429), 99) <= 12
    print("PASS: delays")


def test_quota():
    # Một model hết hạn mức: model kế làm thay ngay, không chờ, rồi quay lại model chính.
    llm.RATE_LIMIT_DELAYS, llm.RATE_LIMIT_REST_SEC = (5.0,), 0.3
    c = Client(lambda m, _n: status(429) if m == "a" else reply())
    started = time.monotonic()
    assert call(c)[1] == "b" and c.models == ["a", "b"] and time.monotonic() - started < 0.25
    pool = llm.ModelPool(["a", "b"])
    pool.failed("a", status(429))
    assert pool.pick("a") == "b"
    time.sleep(0.35)
    assert pool.pick("a") == "a"
    pool.failed("a", status(429, {"retry-after": "3"}))
    time.sleep(0.35)
    assert pool.pick("a") == "b", "phải theo số giây cổng bảo chờ"

    # Hết hạn mức request chung: thử mỗi model một lần rồi mới chờ, và chờ tới khi được.
    llm.RATE_LIMIT_DELAYS = (0.1,)
    c = Client(lambda _m, n: status(429) if n <= 5 else reply())
    call(c)
    assert c.models == ["a", "b", "c", "a", "a", "a"], c.models

    # Chỉ còn một model thì chờ chứ không gọi dồn.
    c = Client(lambda _m, n: status(429) if n <= 2 else reply())
    started = time.monotonic()
    call(c, others=())
    assert len(c.models) == 3 and time.monotonic() - started > 0.15
    print("PASS: quota")


def test_hedge_limits():
    async def slow(sec):
        await asyncio.sleep(sec)
        return reply()

    async def run():
        pool = llm.ModelPool(["a"])
        kw = dict(model="a", messages=[], tools=[], pool=pool, hedge_after=0.1)
        # Chưa biết cổng nhanh chậm: gửi trùng sau mốc gốc.
        c = Client(lambda _m, _n: slow(0.25))
        await llm.create_completion(c, deadline=time.monotonic() + 30, **kw)
        first = len(c.models)
        # Cổng giữ lượt nào cũng chừng đó: không gửi trùng nữa.
        c = Client(lambda _m, _n: slow(0.25))
        await llm.create_completion(c, deadline=time.monotonic() + 30, **kw)
        second = len(c.models)
        # Lượt treo hẳn so với thường lệ thì vẫn gửi trùng.
        c = Client(lambda _m, n: slow(5 if n == 1 else 0.05))
        await llm.create_completion(c, deadline=time.monotonic() + 30, **kw)
        third = len(c.models)
        # Đã gửi nhiều trong phút này: để dành chỗ, không gửi trùng.
        pool._sent.extend([time.monotonic()] * llm.HEDGE_MAX_PER_MIN)
        c = Client(lambda _m, _n: slow(0.8))
        await llm.create_completion(c, deadline=time.monotonic() + 30, **kw)
        return first, second, third, len(c.models), pool.log

    first, second, third, fourth, log = asyncio.run(run())
    assert first > 1 and second == 1 and third == 2 and fourth == 1, (first, second, third, fourth)
    assert sum(e["event"] == "gửi trùng" for e in log) == first
    print("PASS: hedge_limits")


def test_in_flight():
    now = peak = 0

    async def busy():
        nonlocal now, peak
        now += 1
        peak = max(peak, now)
        await asyncio.sleep(0.03)
        now -= 1
        return reply()

    async def run():
        pool, c = llm.ModelPool(["a"]), Client(lambda _m, _n: busy())
        await asyncio.gather(*(pool.send(c, "a", deadline=time.monotonic() + 5) for _ in range(12)))

    asyncio.run(run())
    assert peak == llm.MAX_IN_FLIGHT
    print("PASS: in_flight")


def test_never_past_deadline():
    async def hang(sec):
        await asyncio.sleep(sec)
        return openai.APITimeoutError(REQ)

    # Lượt gửi thêm phải tính lại thời gian còn lại, và không gửi khi sắp hết giờ.
    c = Client(lambda _m, n: hang(c.timeouts[n - 1]))
    started = time.monotonic()
    try:
        call(c, sec=1.0, hedge_after=0.3)
    except openai.APIConnectionError:
        pass
    took = time.monotonic() - started
    assert took < 1.15 and c.timeouts[1] < 0.75 and len(c.timeouts) >= 2, (took, c.timeouts)
    print("PASS: never_past_deadline")


def test_documents_switch():
    answers = Client(lambda m, _n: status(500) if m == "a" else SimpleNamespace(id="r", usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content="chữ"), finish_reason="stop")]))
    with tempfile.TemporaryDirectory() as tmp:
        tl = trajectory.TrajectoryLogger(Path(tmp), "n", "0")
        out = asyncio.run(documents._call_vision(answers, "a", tl, time.monotonic() + 20, ["AA"], llm.ModelPool(["a", "b"])))
    assert out == ("chữ", "stop") and answers.models == ["a", "a", "b"]
    print("PASS: documents_switch")


class Env:
    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        return ExecResult(stdout="ok\n", stderr="", return_code=0)


def run_agent(answer):
    client = Client(answer)
    agent.make_client = lambda **kw: client
    logs, exc = Path(tempfile.mkdtemp()), None
    a = agent.VnptAgent(logs_dir=logs, model_name="openai/t/v-flash", base_url="http://x", model_api_key_name="VNPTAI_API_KEY", model_api_format="openai_chat_completions")
    try:
        asyncio.run(a.run("Làm việc X", Env(), AgentContext()))
    except Exception as e:
        exc = e
    path = logs / "trajectory.json"
    return client, exc, json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def test_keep_finished_work():
    shell = lambda: reply("shell", '{"command": "ls"}')
    client, exc, traj = run_agent(lambda _m, n: shell() if n == 1 else status(400, err="invalid_request"))
    assert exc is None and traj["stop_reason"] == "BadRequestError" and len(traj["steps"]) == 1
    assert client.models[0] == "t/v-swift", "bài thường phải dùng v-swift dù danh sách mở đầu bằng v-flash"

    _, exc, _ = run_agent(lambda _m, _n: status(400, err="invalid_request"))
    assert isinstance(exc, openai.BadRequestError)

    async def forever():
        await asyncio.sleep(60)

    old, agent.HARD_STOP_SEC = agent.HARD_STOP_SEC, 0.8
    started = time.monotonic()
    _, exc, traj = run_agent(lambda _m, n: shell() if n == 1 else forever())
    agent.HARD_STOP_SEC = old
    assert exc is None and traj["stop_reason"] == "TimeoutError" and time.monotonic() - started < 3

    # Model lỗi giữa chừng: model khác làm nốt, nhật ký ghi đúng model đã trả lời.
    _, exc, traj = run_agent(lambda m, n: shell() if n == 1 else status(500) if m == "t/v-swift" else reply())
    assert exc is None and "stop_reason" not in traj and [s["model"] for s in traj["steps"]] == ["t/v-swift", "t/v-flash"]
    assert [e["event"] for e in traj["gateway"]] == ["500", "500"] and traj["gateway"][0]["model"] == "t/v-swift"
    print("PASS: keep_finished_work")


def test_limit_reason():
    """Lỗi 429 ghi kèm lý do và số hạn mức còn lại, không lộ khóa; lỗi khác giữ nguyên dạng cũ."""
    key = "sk-" + "abcDEF123456" * 3
    r = httpx.Response(429, headers={"x-ratelimit-remaining-tokens": "0", "Retry-After": "12", "x-khac": "1"}, request=httpx.Request("POST", "http://x"))
    exc = openai.RateLimitError("x", response=r, body={"error": {"message": f"Limit type: tokens. Current limit: 80000, key {key}", "code": "429"}})
    c = Client(lambda _m, n: exc if n == 1 else status(500))
    pool = llm.ModelPool(["a"])

    async def go():
        for _ in range(2):
            try:
                await pool.send(c, "a", deadline=time.monotonic() + 5)
            except openai.APIError:
                pass
    asyncio.run(go())
    a, b = pool.log
    assert a["event"] == "429" and "Limit type: tokens. Current limit: 80000" in a["ly_do"] and "abcDEF" not in str(a), a
    assert a["header"] == {"x-ratelimit-remaining-tokens": "0", "retry-after": "12"} and set(b) == {"sec", "model", "event"}, (a, b)
    assert llm.limit_reason(ValueError("x")) == {}
    print("PASS: limit_reason")


if __name__ == "__main__":
    test_delays()
    test_limit_reason()
    llm.RETRY_DELAYS, llm.RATE_LIMIT_DELAYS, llm.MIN_CALL_SEC = (0.01, 0.02), (0.01,), 0.1
    test_pool()
    test_quota()
    test_hedge_limits()
    test_in_flight()
    test_switch_and_wait()
    test_never_past_deadline()
    test_documents_switch()
    test_keep_finished_work()
