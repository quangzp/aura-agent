"""Luồng "tep" trên 10 đề lạ (cần VNPTAI_API_KEY, quyền root để cô lập code): python tep_la.py LẦN TỆP_RA [LỌC]. Lời nhắc và vòng sửa lấy thẳng từ harness."""
import json,os,sys,time,subprocess,shutil
K=str(__import__("pathlib").Path(__file__).resolve().parents[2]); sys.path[:0]=[K+"/kit",K+"/kit/harness/cong_cu",K+"/thu_nghiem/khung_chung"]
import httpx,openpyxl
import de_la
from harness.bon_don_vi import quy_tac as q
from harness.bon_don_vi.thuc_thi import THU_VIEN
CC=K+"/kit/harness/cong_cu/"; G='/tmp/cbx/la'
os.makedirs(G+'/cc',exist_ok=True)
for f in('co_ban.py','thu_vien.zip'): shutil.copy(CC+f,G+'/cc/'+f)
os.chmod('/tmp/cbx',0o755); subprocess.run(['chmod','-R','a+rX',G+'/cc'])
may=httpx.Client(timeout=200); lien=0
def hoi(tin,nhiet):
    global lien
    while True:
        r=may.post('https://api.genai.vnpt.vn/llm/v1/chat/completions',headers={'Authorization':'Bearer '+os.environ['VNPTAI_API_KEY']},json={'model':'vnptai-hackathon-2026/v-pro','temperature':nhiet,'max_tokens':q.MAX_TOKENS,'messages':tin})
        if r.status_code==429:
            lien+=1
            if lien>=6: sys.exit('429 sáu lần liền, dừng')
            time.sleep(62-time.time()%60); continue
        r.raise_for_status(); lien=0; time.sleep(3)
        return r.json()['choices'][0]['message']['content'] or '',r.json()['usage']['completion_tokens']
ra=sys.argv[2]; loc=sys.argv[3] if len(sys.argv)>3 else ''
xong={(d['de'],d['lan']) for d in map(json.loads,open(ra))} if os.path.exists(ra) else set()
for i in range(int(sys.argv[1])):
    for ten,d in de_la.DE.items():
        if loc not in ten or (ten,i) in xong: continue
        W=f'{G}/{ten}_{i}'; shutil.rmtree(W,ignore_errors=True); os.makedirs(W+'/output'); os.chmod(W+'/output',0o777)
        wb=openpyxl.Workbook(); wb.remove(wb.active)
        for b,ds in d['dl'].items():
            w=wb.create_sheet(b); cot=list(dict.fromkeys(k for x in ds for k in x)); w.append(cot)
            for x in ds: w.append([x.get(k) for k in cot])
        wb.save(W+'/du_lieu.xlsx'); tep=W+'/output/ket_qua.json'
        k=json.loads(subprocess.run([sys.executable,CC+'doc.py','--khung',W+'/du_lieu.xlsx'],capture_output=True,text=True).stdout)
        de=d['de']+f'\n\nDữ liệu nằm trong `{W}/du_lieu.xlsx`, mỗi bảng một sheet. Ghi kết quả (đúng dạng đề nói) vào `{tep}` dạng JSON UTF-8.'
        nhac=q.LOI_NHAC_TEP.format(tep=tep,de=de,quy_dinh='Nằm cả trong đề bài.',thu_vien=THU_VIEN,du_lieu=k['chu'],khung=q.KHUNG.format(khung='\n'.join(k['khung'])) if k['khung'] else '')
        tin=[{'role':'user','content':nhac}]; dung=json.loads(json.dumps(d['dung'],ensure_ascii=False,default=str)); ls=[]; tk=0; hong=0
        while len(ls)<q.LAN_VIET:
            chu,n=hoi(tin,.6 if hong else .2); tk+=n; s=q.lay_script(chu,())
            if not s:
                hong+=1; ls.append({'loi':'không có script','chu':chu}); 
                if hong>1: break
                continue
            hong=0
            if os.path.exists(tep): os.remove(tep)
            try:
                p=subprocess.run(['unshare','-n','setpriv','--reuid=65534','--regid=65534','--clear-groups','--no-new-privs','/usr/bin/python3','-B','-'],input=s,capture_output=True,text=True,timeout=40,cwd=W+'/output',env={'PATH':'/usr/bin:/bin','PYTHONPATH':f'{G}/cc/thu_vien.zip:{G}/cc','PYTHONIOENCODING':'utf-8'}); log=p.stdout+p.stderr; rc=p.returncode
            except subprocess.TimeoutExpired: log,rc='chạy quá 40 giây',1
            kq=None; loi=''
            try: kq=json.load(open(tep))
            except Exception as e: loi=f'chưa ghi được tệp: {e}'
            if rc: loi=log[-2500:]
            ls.append({'loi':loi,'dung':kq==dung,'kq':kq,'chu':chu,'ra':log[-800:]})
            if not loi: break
            tin=[tin[0],{'role':'user','content':q.SUA_TEP.format(script=s,loi=loi[:4000])}]
        open(ra,'a').write(json.dumps({'de':ten,'lan':i,'luot':ls,'token':tk,'khung':len(k['khung'])},ensure_ascii=False)+'\n')
        print(ten,i,['Đ' if x.get('dung') else 'LỖI '+x['loi'][-80:].replace('\n',' ') if x['loi'] else 'SAI' for x in ls],tk,'khung',len(k['khung']),flush=True)
