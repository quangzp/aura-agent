import asyncio,base64,json,re,sys,time
from pathlib import Path
from openai import AsyncOpenAI,RateLimitError,APITimeoutError
sys.stdout.reconfigure(encoding='utf8')
K=Path("D:/GENAI/K3/vnpt/vnptai-track2-kit-public-100/kit");D=Path("nut")
env=dict(l.strip().split("=",1) for l in open(K/".env.team",encoding="utf-8") if "=" in l and not l.startswith("#"))
c=AsyncOpenAI(api_key=env["VNPTAI_API_KEY"].strip("\"'"),base_url=env["VNPTAI_BASE_URL"].strip("\"'"),max_retries=0,timeout=25)
N=json.load(open(D/"nhan.json",encoding="utf8"))
async def main():
    for md in sys.argv[1:]:
        h=0
        for n in N:
            k=n["anh"][0];B={int(l.split()[0]):list(map(int,l.split()[1:])) for l in open(D/f"f{k}.txt")}
            u="data:image/png;base64,"+base64.b64encode((D/f"f{k}.png").read_bytes()).decode();r=None
            for _ in range(5):
                try:
                    r=await c.chat.completions.create(model="vnptai-hackathon-2026/"+md,temperature=0,max_tokens=300,messages=[{"role":"user","content":[{"type":"image_url","image_url":{"url":u}},{"type":"text","text":f"Trong ảnh màn hình, mỗi phần tử có khung đỏ và một số trắng trên nền đỏ ở ngay bên trái khung. Phần tử nào là {n['muc_tieu']}? Với một dòng trong bảng, chọn một ô bất kỳ thuộc đúng dòng đó. Chỉ trả về JSON {{\"so\": số}}."}]}]);break
                except(RateLimitError,APITimeoutError) as x: print("  chờ",type(x).__name__,flush=True);await asyncio.sleep(12)
            s=r.choices[0].message.content if r else "";m=re.search(r'"so"\s*:\s*(\d+)',s);b=B.get(int(m[1])) if m else None
            p=(b[0]+b[2]//2,b[1]+b[3]//2) if b else None;a,t,e,f=n["khung"];ok=bool(p) and a<=p[0]<=e and t<=p[1]<=f;h+=ok
            print(md,n["muc_tieu"][:40],"|",s[:40].replace("\n"," "),"|",p,"thật",((a+e)//2,(t+f)//2),ok,r and r.usage.total_tokens,flush=True)
        print("==",md,h,"/10",flush=True)
asyncio.run(main())
