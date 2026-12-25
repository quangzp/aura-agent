import json,glob,os,sys
sys.stdout.reconfigure(encoding='utf8')
M=json.load(open('muse/muse12.json',encoding='utf8'))
for d in sorted(glob.glob('jobs-scr2/*/*__*')):
    r=json.load(open(d+'/result.json',encoding='utf8')) if os.path.exists(d+'/result.json') else {}
    t=json.load(open(d+'/agent/trajectory.json',encoding='utf8'));S=t['steps'];n=os.path.basename(d).split('__')[0]
    print('\n#####',n,(r.get('exception_info')or{}).get('exception_type'),'steps',len(S),'sec',round(S[-1]['elapsed_sec']),'tok',t['total_input_tokens'])
    for f in glob.glob(d+'/artifacts/app/output/**/*',recursive=True):
        if os.path.isfile(f):print('OUT',f.split('output')[-1],open(f,encoding='utf8',errors='replace').read()[:500])
    print('MUSE',str([v for k,v in M.items() if n in k])[:700])
    for s in S:
        for c,o in zip(s['tool_calls'],s['tool_results']):
            a=c.get('arguments');a=a if isinstance(a,str) else json.dumps(a,ensure_ascii=False)
            print(s.get('step'),round(s['elapsed_sec']),c['name'],a[:230].replace('\n',' '),'=>',str(o['output'])[:230].replace('\n',' ; '))
