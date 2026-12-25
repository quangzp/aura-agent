"""Dựng image, tự kiểm theo giới hạn vòng 2 của BTC, rồi xuất image.tar.gz và code.zip vào nop-bai/out."""
import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
OUT = HERE / "out"
STAGE = OUT / "ma-nguon"
REPORT = HERE / "bao_cao_ky_thuat.pdf"
IMAGE = "vnptai-harness:v1"
GIOI_HAN = [
    "--rm", "--network", "none", "--read-only", "--user", "65534:65534",
    "--tmpfs", "/tmp:size=1g", "--tmpfs", "/work:size=1g", "-e", "HOME=/work",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "4g", "--cpus", "2",
    "-e", "LITELLM_LOCAL_MODEL_COST_MAP=True",
]
IMPORT_CHECK = """
import importlib, importlib.metadata, platform
from harbor.agents.base import BaseAgent
m, c = '{path}'.split(':')
cls = getattr(importlib.import_module(m), c)
assert issubclass(cls, BaseAgent), 'lớp agent phải là lớp con BaseAgent'
print('OK', platform.python_version(), 'harbor', importlib.metadata.version('harbor'))
"""
HASH_IN_IMAGE = """
import hashlib, json, pathlib
root = pathlib.Path('harness')
print(json.dumps({p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}))
"""


def buoc(n: int, text: str) -> None:
    print(f"[{n}/8] {text}", flush=True)


def docker(*args: str, stdin: str | None = None) -> str:
    done = subprocess.run(["docker", *args], input=stdin, capture_output=True, encoding="utf-8")
    if done.returncode:
        sys.exit(f"LỖI: docker {args[0]} thất bại\n{done.stdout[-1500:]}{done.stderr[-3000:]}")
    return done.stdout.strip()


def ma_bam(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def dung_ban_sao() -> None:
    shutil.rmtree(STAGE, ignore_errors=True)
    shutil.copytree(KIT / "harness", STAGE / "harness", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("submission.json", "Dockerfile", "requirements.txt", "README.md"):
        shutil.copy(HERE / name, STAGE / name)


def quet_bi_mat() -> None:
    env_file = KIT / ".env.team"
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.is_file() else []
    pairs = [line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#")]
    keys = [value.strip().strip("\"'").encode() for name, value in pairs if "KEY" in name and value.strip()]
    if not keys:
        print("      CHÚ Ý: không thấy key trong kit/.env.team để đối chiếu, chỉ kiểm tên tệp")
    for path in (p for p in STAGE.rglob("*") if p.is_file()):
        if path.name.startswith(".env") or any(key in path.read_bytes() for key in keys):
            sys.exit(f"LỖI: {path.relative_to(STAGE)} chứa key hoặc là tệp .env")


def kiem_cau_hinh() -> None:
    info = json.loads(docker("image", "inspect", IMAGE))[0]
    config = info["Config"]
    if info["Architecture"] != "amd64" or config["WorkingDir"] != "/harness" or config.get("Volumes"):
        sys.exit(f"LỖI: cấu hình image sai: {info['Architecture']} {config['WorkingDir']} VOLUME={config.get('Volumes')}")


def so_khop_ma() -> None:
    in_image = json.loads(docker("run", *GIOI_HAN, "--entrypoint", "python", IMAGE, "-c", HASH_IN_IMAGE))
    root = STAGE / "harness"
    in_zip = {p.relative_to(root).as_posix(): ma_bam(p) for p in root.rglob("*") if p.is_file()}
    if in_image != in_zip:
        sys.exit(f"LỖI: mã trong image khác mã nguồn: {sorted(set(in_image.items()) ^ set(in_zip.items()))}")
    print(f"      {len(in_zip)} tệp trùng khớp")


def xuat_tep() -> None:
    image_file, code_file = OUT / "image.tar.gz", OUT / "code.zip"
    missing_report = OUT / "code-THIEU-BAO-CAO.zip"
    for old in (image_file, code_file, missing_report):
        old.unlink(missing_ok=True)
    with subprocess.Popen(["docker", "save", IMAGE], stdout=subprocess.PIPE) as save:
        with gzip.open(image_file, "wb", compresslevel=6) as out:
            shutil.copyfileobj(save.stdout, out, 1 << 20)
    if save.returncode:
        sys.exit("LỖI: docker save thất bại")
    if not REPORT.is_file():
        code_file = missing_report
    with zipfile.ZipFile(code_file, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(p for p in STAGE.rglob("*") if p.is_file()):
            z.write(path, path.relative_to(STAGE).as_posix())
        if REPORT.is_file():
            z.write(REPORT, REPORT.name)
    for path, limit in ((image_file, 2 * 10**9), (code_file, 10**9)):
        if path.stat().st_size > limit:
            sys.exit(f"LỖI: {path.name} nặng {path.stat().st_size / 1e6:.0f} MB, quá giới hạn")
    lines = [f"{ma_bam(p)}  {p.name}" for p in (image_file, code_file)]
    (OUT / "sha256.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    for path, line in zip((image_file, code_file), lines):
        print(f"      {line}  {path.stat().st_size / 1e6:.1f} MB")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    agent_path = json.loads((HERE / "submission.json").read_text(encoding="utf-8"))["agent_import_path"]
    buoc(1, "Gom mã nguồn")
    dung_ban_sao()
    buoc(2, "Quét key")
    quet_bi_mat()
    buoc(3, "Dựng image")
    docker("build", "--platform", "linux/amd64", "-t", IMAGE, str(STAGE))
    buoc(4, "Kiểm cấu hình image")
    kiem_cau_hinh()
    buoc(5, "Kiểm import theo lệnh của BTC")
    out = docker("run", *GIOI_HAN, "--entrypoint", "python", IMAGE, "-c", IMPORT_CHECK.format(path=agent_path))
    print(f"      {out}")
    if not (out.startswith("OK 3.12.") and out.endswith("harbor 0.27.0")):
        sys.exit("LỖI: sai phiên bản Python hoặc Harbor")
    buoc(6, "Chạy thử harness trong image")
    smoke = (HERE / "kiem_tra_image.py").read_text(encoding="utf-8")
    print(docker("run", *GIOI_HAN, "-i", "-e", f"AGENT_IMPORT_PATH={agent_path}", "--entrypoint", "python", IMAGE, "-", stdin=smoke))
    buoc(7, "So mã trong image với mã nguồn")
    so_khop_ma()
    buoc(8, "Xuất tệp nộp")
    xuat_tep()
    print("XONG" if REPORT.is_file() else "CHƯA NỘP ĐƯỢC: thiếu nop-bai/bao_cao_ky_thuat.pdf")


if __name__ == "__main__":
    main()
