"""Compare three backends on the same 48 role inputs; collect only missing DeepSeek replies."""
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from statistics import median
import csv,json,math,sys

from model_extension_receipts import upper
from score_multimodel import read

ROOT=Path(__file__).resolve().parents[1]/'multi-model/model-extension'
BANK=ROOT/'factor-confirmation/answer-bank'
OUT=ROOT/'backend-prompts'
DS='deepseek-flash'
MODELS=[DS,'glm-5.3-flash','minimax-m3.1-flash']
def path(s,r,m):return (OUT if m==DS else BANK)/f'{s}-{m}-{r}.json'
def bound(request):return (3*(len(json.dumps(request).encode())+128)+request['max_tokens']*12)/1e6
def main():
    cases=read(BANK/'registration.json')['cases']
    prompts=[(c,r) for c in cases for r in 'AB']
    if 'score' not in sys.argv:
        from multimodel_deadlines import Compiler
        OUT.mkdir(exist_ok=True)
        reg=OUT/'registration.json'
        if not reg.exists():
            worst=0
            for c,r in prompts:
                request=read(path(c['seed'],r,MODELS[1]))['request'].copy()
                request.update(model=DS,thinking={'type':'disabled'})
                worst+=bound(request)
            assert worst<=.43
            reg.write_text(json.dumps(dict(seeds=[c['seed'] for c in cases],units='48 role prompts on 24 seeds from the original held-out answer bank',models=MODELS,rule='Secondary extension after seeing the two-provider results. Win is the correct compiled catalog label. Compare all fixed prompts and use seed-paired sign tests with Holm correction over the three contrasts. No additional native play for this extension.',max_tokens=512,cash_reserve_cny=.43,max_charge_cny=worst),indent=2))
        def acquire(arg):
            case,r=arg
            dest=path(case['seed'],r,DS)
            if dest.exists():return
            clue=next(e['request'] for e in case['events'] if e['role']==r)
            Compiler(DS,dest).complete('',json.dumps(dict(catalog=case['catalog'],request=clue)),dict(role=r,seed=case['seed'],study='matched backend extension'))
        with ThreadPoolExecutor(3) as pool:list(pool.map(acquire,prompts))
    scores={};ids=[];summary={};charge=0.;trace=[]
    for m in MODELS:
        counts=dict(correct=0,wrong_label=0,invalid=0,length=0,no_receipt=0)
        latency=[]
        for case,r in prompts:
            s=case['seed'];j=read(path(s,r,m))
            ref=read(path(s,r,MODELS[1]))['request']
            assert all(j['request'][k]==ref[k] for k in ['messages','max_tokens','temperature','response_format'])
            reply=j.get('reply',{});c=(reply.get('choices') or [{}])[0]
            expected=next(t['expected'] for t in case['checkpoints'] if t['role']==r)
            success=bool(j.get('compiled_sign')==expected);scores[s,r,m]=int(success)
            key='correct' if success else 'wrong_label' if j.get('compiled_sign') is not None else 'no_receipt' if not reply.get('id') else 'length' if c.get('finish_reason')=='length' else 'invalid'
            counts[key]+=1
            trace.append(dict(seed=s,role=r,backend=m,clue=ref['messages'][1]['content'].split('\nCatalog:',1)[0],expected=expected,
                              returned=j.get('compiled_sign') or '',result=key,finish=c.get('finish_reason',''),reply_id=reply.get('id',''),
                              service_s=round(j['finished']-j['started'],3),output_tokens=reply.get('usage',{}).get('completion_tokens','')))
            if reply.get('id'):
                ids.append(reply['id']);latency.append(j['finished']-j['started'])
            if m==DS:charge+=upper(dict(j,conservative_cost_cny=bound(j['request'])))
        summary[m]=dict(**counts,replies=len(latency),median_s=median(latency) if latency else None)
    assert len(set(ids))==len(ids) and charge<=.43
    comparisons=[]
    for a,b in combinations(MODELS,2):
        ds=[sum(scores[c['seed'],r,a]-scores[c['seed'],r,b] for r in 'AB') for c in cases]
        pos=sum(v>0 for v in ds);neg=sum(v<0 for v in ds);n=pos+neg
        comparisons.append(dict(a=a,b=b,positive=pos,negative=neg,ties=24-n,p=min(1.,2*sum(math.comb(n,k) for k in range(min(pos,neg)+1))/2**n)))
    last=0.
    for i,c in enumerate(sorted(comparisons,key=lambda x:x['p'])):
        last=max(last,min(1.,(len(comparisons)-i)*c['p']));c['holm']=last
    result=dict(models=summary,contrasts=comparisons,unique_ids=len(ids),additional_replies=summary[DS]['replies'],deepseek_upper_cny=charge)
    with (OUT/'SuperAgent-OpenRA-144-Model-Replies.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(trace[0]));writer.writeheader();writer.writerows(sorted(trace,key=lambda row:(row['seed'],row['role'],row['backend'])))
    (OUT/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
if __name__=='__main__':main()

