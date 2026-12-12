"""Matched, fixed-input 2x2 diagnostic of output cap and requested reasoning effort."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import csv,json,os,random,hashlib,time,urllib.request
from multimodel_match import SERVICES

def score(root):
    reg=json.loads((root/'registration.json').read_text())
    rows=[]
    for run in reg['order']:
        name,model,cap,effort=run
        reply=json.loads((root/f'{name}-{model}-{cap}-{effort}.json').read_text(encoding='utf8'))
        expected=reg['identities'][name];api=reply.get('reply',{});c=(api.get('choices') or [{}])[0]
        content=(c.get('message') or {}).get('content') or ''
        try:
            text=content.strip()
            if text.startswith('```') and text.endswith('```'):text=text.split('\n',1)[1][:-3].strip()
            obj=json.loads(text)
        except (ValueError,IndexError):obj={}
        if not isinstance(obj,dict):obj={}
        u=api.get('usage',{});stop=c.get('finish_reason')=='stop'
        valid=stop and isinstance(obj.get('plan'),dict) and all(obj.get(k)==v for k,v in expected.items())
        rows.append(dict(request_id=name,role=expected['role'],tick=expected['observation_tick'],model=model,cap=cap,effort=effort,
            id=api.get('id',''),finish_reason=c.get('finish_reason',''),well_formed=int(valid),has_python=int(bool(obj.get('python_program'))),
            service_s=round(reply['finished']-reply['started'],3),input_tokens=u.get('prompt_tokens',0),output_tokens=u.get('completion_tokens',0),
            reasoning_tokens=(u.get('completion_tokens_details') or {}).get('reasoning_tokens','')))
    with (root/'results.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    return rows

def main(root):
    root.mkdir(exist_ok=False,parents=True)
    source=root.parent/'paired'/'97701-deepseek-flash'
    requests=[json.loads(p.read_text(encoding='utf8')) for p in sorted(source.glob('*-request.json'))]
    models=['glm-5.3-flash','minimax-m3.1-flash'];jobs=[];identities={};hashes={}
    for threshold in (3000,6000):
        for role in ('strategy','logistics','tactics'):
            r=next(v for v in requests if v['request']['observation_tick']>=threshold and v['request']['role']==role)
            v=r['request'];name=v['request_id'];msg=json.dumps(r['messages'],ensure_ascii=False).encode()
            (root/(name+'-messages.json')).write_bytes(msg)
            hashes[name]=hashlib.sha256(msg).hexdigest()
            identities[name]={k:v[k] for k in ('request_id','role','observation_tick','episode_id','task_version')}
            jobs.extend((name,m,n,e) for m in models for n in (2048,8192) for e in ('default','low'))
    random.Random(97901).shuffle(jobs)
    reg=dict(order=jobs,identities=identities,sha256=hashes,timeout=110,workers=3,source='First request per role at or after ticks 3000 and 6000 in 97701 DeepSeek; the same source messages are sent to all four settings.',
        endpoint='complete JSON, required identity fields equal and plan object present. No world is advanced and this is not a native acceptance score.')
    (root/'registration.json').write_text(json.dumps(reg,indent=2))
    def job(params):
        name,m,cap,effort=params
        url,key=SERVICES[m];p=dict(model=m,messages=json.loads((root/(name+'-messages.json')).read_text(encoding='utf8')),
            temperature=0,response_format={'type':'json_object'},max_tokens=cap)
        if effort=='low':p['reasoning_effort']='low'
        h={'Authorization':'Bearer '+os.environ[key],'User-Agent':'SuperAgent-OpenRA/1.0','Content-Type':'application/json',
           'x-opencode-session':f'ra-output-97901-{name}-{m}-{cap}-{effort}'}
        rec={'started':time.monotonic()}
        try:
            with urllib.request.urlopen(urllib.request.Request(url,data=json.dumps(p).encode(),headers=h),timeout=110) as f:rec['reply']=json.load(f)
        except Exception as ex:rec['error']=type(ex).__name__+': '+str(ex)[:150]
        rec['finished']=time.monotonic()
        (root/f'{name}-{m}-{cap}-{effort}.json').write_text(json.dumps(rec,ensure_ascii=False),encoding='utf8')
    with ThreadPoolExecutor(3) as ex:list(ex.map(job,jobs))
    score(root)
if __name__=='__main__':
    import sys
    if len(sys.argv)>2 and sys.argv[2]=='score':score(Path(sys.argv[1]))
    else:main(Path(sys.argv[1]))

