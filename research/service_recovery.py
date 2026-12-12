"""Repeat matched Go starts whose effective run got no reply during a 429 outage."""
import datetime as dt
import http.client
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from model_extension import OUT, play
from score_multimodel import read, stream, game

STUDY = OUT.parent
TECH = STUDY / 'recovery'
DEST = STUDY / 'service-recovery'
REG = DEST / 'registration.json'
QUOTA = STUDY / 'admissions/go-quota.json'

def save(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2), encoding='utf8')
    tmp.replace(path)

def usage():
    connection = http.client.HTTPSConnection('opencode.ai', timeout=12)
    try:
        connection.request('GET','/inference/go/v1/usage',headers={'Authorization':'Bearer '+os.environ['OPENCODE_GO_API_KEY']})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError(f'Usage endpoint returned {response.status}')
        return json.load(response)['usage']
    finally:
        connection.close()

def update_quota():
    import psutil
    snapshot = read(QUOTA)
    window = usage()
    reset_times = [dt.datetime.fromisoformat(v['resetsAt'].replace('Z','+00:00')).timestamp()
                   for v in window.values() if v.get('status')=='rate-limited' or ('status' not in v and v['percent']>=100)]
    snapshot['recent_usage'] = {k:{n:v[n] for n in ('status','percent','resetsAt') if n in v} for k,v in window.items()}
    if reset_times:
        snapshot['resume_epoch'] = max(reset_times) + 60
        save(QUOTA,snapshot)
        return False
    snapshot['resume_epoch'] = 0
    for waiter in snapshot.get('legacy_waiters',[]):
        try:
            process = psutil.Process(waiter['pid'])
            args = process.cmdline()
            if (abs(process.create_time()-waiter['created'])<.01 and '--out' in args
                    and Path(args[args.index('--out')+1]).name==waiter['case']):
                process.resume()
        except psutil.NoSuchProcess:
            pass
    snapshot['legacy_waiters'] = []
    save(QUOTA,snapshot)
    return True

def missing_service(folder):
    records = list(stream(folder,'model-calls.jsonl'))
    return any(r.get('error')=='HTTP 429' for r in records) and not any((r.get('reply') or {}).get('id') for r in records)

def main():
    DEST.mkdir(exist_ok=True)
    reg = read(REG) if REG.exists() else dict(
        rule='Supplementary sensitivity analysis registered after observing HTTP 429 and before service repeats. For each registered Go arm, use the primary outcome or its exact-seed technical repeat if the primary was interrupted. Repeat that configuration once only if it has zero provider replies and a logged HTTP 429. Retain every original attempt and every service repeat. Rate-limited games with any reply remain in their original position.',
        registered_at=dt.datetime.now().astimezone().isoformat(),games=[])
    save(REG,reg)
    considered = set()
    interrupted = {}
    submitted = {}
    next_check = 0
    workers=6
    with ThreadPoolExecutor(workers) as pool:
        while True:
            tech = read(TECH/'registration.json')
            for report in sorted(OUT.glob('*/report.json')):
                case = report.parent.name
                s,k = case.split('-',1)
                if case in considered or k in ('deepseek-flash','resident'):
                    continue
                folder = report.parent
                if case not in interrupted:
                    interrupted[case]=read(report)['status'] in ('failed','infrastructure_interruption') and game(folder,k,int(s))[0]['outcome']=='interrupted'
                if interrupted[case]:
                    folder = TECH/case
                    if not (folder/'report.json').exists():
                        continue
                if missing_service(folder) and [int(s),k] not in reg['games']:
                    reg['games'].append([int(s),k])
                    save(REG,reg)
                considered.add(case)
            for case,task in list(submitted.items()):
                if task.done():
                    task.result()
                    del submitted[case]
            snapshot=read(QUOTA)
            if time.time() >= max(snapshot['resume_epoch'], next_check):
                try:
                    update_quota()
                    next_check=time.time()+180
                except (OSError,ValueError) as error:
                    print('Quota recheck',type(error).__name__,flush=True)
                    next_check=time.time()+30
            route_file=DEST/'route-registration.json'
            direct=read(route_file)['minimax_direct'] if route_file.exists() else []
            quota_closed=bool(read(QUOTA)['resume_epoch'])
            for s,k in reg['games']:
                case=f'{s}-{k}'
                if len(submitted)>=workers:break
                if quota_closed and case not in direct:continue
                if case in submitted or (DEST/case/'report.json').exists():continue
                submitted[case]=pool.submit(play,(s,k),DEST)
            if tech.get('closed') and not submitted and all((DEST/f'{s}-{k}'/'report.json').exists() for s,k in reg['games']):
                reg['closed']=True
                save(REG,reg)
                return
            time.sleep(15)

if __name__=='__main__':
    main()
