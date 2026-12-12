"""Use closed DeepSeek receipts and official tariff windows to recycle the final cash reserve."""
import datetime as dt
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
from model_extension import OUT,DS,play
from score_multimodel import stream,game
ZONE=dt.timezone(dt.timedelta(hours=8))
def read(p):return json.loads(p.read_text(encoding='utf8'))
def upper(record):
    reply=record.get('reply',{})
    usage=reply.get('usage',{})
    if not {'prompt_tokens','completion_tokens'}<=usage.keys():return record['conservative_cost_cny']
    hit=usage.get('prompt_cache_hit_tokens',0)
    high=(.04*hit+2*(usage['prompt_tokens']-hit)+8*usage['completion_tokens'])/1e6
    # Give a reply the higher rate if any minute around its service interval can be peak.
    stamp=reply.get('created')
    if not isinstance(stamp,int):return high
    radius=int(max(120,record['finished']-record['started']+60))
    for sec in range(stamp-radius,stamp+radius+60,60):
        t=dt.datetime.fromtimestamp(sec,ZONE)
        if t.weekday()<5 and (9<=t.hour<12 or 14<=t.hour<18):return high
    return high/2

def match_cost_bound(folder, report, jobs):
    logged=sum(upper(j) for j in jobs)
    if report['status'] in ('failed','infrastructure_interruption'):
        issued={e['request_id'] for e in stream(folder,'events.jsonl') if e['kind']=='model_request'}
        issued.update(report.get('dispatch_file_ids',[]))
        issued.update(p.name.removesuffix('-request.json') for p in folder.glob('research-*-request.json'))
        if issued.difference(j['request_id'] for j in jobs):
            return 2.
    return logged
def main():
    reg=OUT/'receipt-release.json'
    if not reg.exists():reg.write_text(json.dumps(dict(rule='After the first reservation pass closes, reprice closed token receipts at official cache and time-window rates with a 120s boundary guard. Unreceipted API calls retain their full conservative reservation. Fund further complete games in the original shuffled order only if their 2 CNY reservations fit inside 20 CNY total. No change to per-game controls.',source='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',cap_cny=20,started=[]),indent=2))
    while True:
        orig=read(OUT/'spend-registration.json')
        if 'upper_charged_cny' in orig:break
        time.sleep(20)
    cfg=read(reg)
    cap=float(cfg['cap_cny'])
    def save():
        temporary=reg.with_suffix('.tmp')
        temporary.write_text(json.dumps(cfg,indent=2),encoding='utf8')
        temporary.replace(reg)
    bank=OUT.parent/'backend-prompts/results.json'
    while not bank.exists():time.sleep(5)
    bank_cost=read(bank)['deepseek_upper_cny']
    used=orig['first']+orig['started']+cfg['started']
    def cost(s,base=OUT):
        folder=base/f'{s}-{DS}'
        if not (folder/'report.json').exists():return 2.
        jobs=list(stream(folder,'model-calls.jsonl'))
        return match_cost_bound(folder,read(folder/'report.json'),jobs)
    retries=cfg.setdefault('funded_repeats',[])
    recovery=OUT.parent/'recovery'
    def total():return bank_cost+sum(cost(s) for s in used)+sum(cost(s,recovery) for s in retries)
    def finish(seed,base):
        folder=base/f'{seed}-{DS}'
        report=folder/'report.json'
        if not folder.exists():
            from close_interrupted import active
            if folder.resolve() not in active():
                play((seed,DS),base)
        while not report.exists():time.sleep(5)
    # A resumed allocator inherits every existing reservation and game directory.
    initial=orig['first']+orig['started']
    for s in initial:finish(s,OUT)
    # The initial ten retain their original registration. Give interrupted starts a
    # separate exact-seed repeat before committing the next receipt-funded game.
    interrupted=[s for s in initial if read(OUT/f'{s}-{DS}'/'report.json')['status'] in ('failed','infrastructure_interruption') and game(OUT/f'{s}-{DS}',DS,s)[0]['outcome']=='interrupted']
    for s in interrupted:
        if s in retries or total()+2>cap:continue
        retries.append(s);save()
        finish(s,recovery)
    parallel=cfg.get('parallel_games',3)
    with ThreadPoolExecutor(parallel) as pool:
        pending={pool.submit(finish,s,OUT) for s in cfg['started'] if not (OUT/f'{s}-{DS}'/'report.json').exists()}
        while True:
            received=total()
            assert received<=cap+.0001
            remaining=[s for s in orig['candidates'] if s not in used]
            n=min(len(remaining),int((cap-received)//2),parallel-len(pending))
            if n:
                extra=remaining[:n]
                cfg['started'].extend(extra);used.extend(extra)
                save()
                pending.update(pool.submit(finish,s,OUT) for s in extra)
            if pending:
                done,pending=wait(pending,return_when=FIRST_COMPLETED)
                for job in done:job.result()
            else:
                open_retries=[s for s in retries if not (recovery/f'{s}-{DS}'/'report.json').exists()]
                if open_retries:
                    for s in open_retries:finish(s,recovery)
                    continue
                break
    cfg['receipt_upper_cny']=total()
    cfg['prompt_bank_upper_cny']=bank_cost
    cfg['repeat_receipt_upper_cny']=sum(cost(s,recovery) for s in retries)
    cfg['all_seeds']=used
    save()
    print(len(used),cfg['receipt_upper_cny'],flush=True)
if __name__=='__main__':main()
