"""Collect every exact-seed technical repeat under the common admission limit."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from model_extension import OUT,play,DS
from score_multimodel import game
DEST=OUT.parent/'recovery'
def read(p):return json.loads(p.read_text(encoding='utf8'))
def main():
    DEST.mkdir(exist_ok=True)
    file=DEST/'registration.json'
    reg=read(file)
    def save():
        tmp=file.with_suffix('.tmp');tmp.write_text(json.dumps(reg,indent=2));tmp.replace(file)
    def done(s,k):return (DEST/f'{s}-{k}'/'report.json').exists()
    handled=set()
    pending={}
    with ThreadPoolExecutor(4) as pool:
        while True:
            release=read(OUT/'receipt-release.json')
            for rep in sorted(OUT.glob('*/report.json')):
                case=rep.parent.name
                if case in handled:continue
                s,k=case.split('-',1);s=int(s)
                if read(rep)['status'] not in ('failed','infrastructure_interruption'):
                    handled.add(case);continue
                row,_=game(rep.parent,k,s)
                if row['outcome']!='interrupted':handled.add(case);continue
                if k==DS and s not in release.get('funded_repeats',[]):
                    continue
                job=[s,k]
                if job not in reg['games']:
                    reg['games'].append(job);save()
                if k!=DS and not done(s,k):
                    pending[case]=pool.submit(play,job,DEST)
                handled.add(case)
            for case,job in list(pending.items()):
                if job.done():job.result();del pending[case]
            if 'all_seeds' in release:
                from model_extension_score import schedule
                if all((OUT/f'{s}-{k}'/'report.json').exists() for s,k in schedule()) and all(done(s,k) for s,k in reg['games']) and not pending:
                    original={p.parent.name for p in OUT.glob('*/report.json')}
                    if all(c.endswith('-'+DS) for c in original-handled):
                        reg['unfunded_deepseek']=[[int(c.split('-',1)[0]),DS] for c in sorted(original-handled)]
                        reg['closed']=True;save();return
            time.sleep(10)
if __name__=='__main__':main()
