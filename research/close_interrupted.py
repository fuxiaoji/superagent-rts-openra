"""Close missing controller reports using preserved native files after process disappearance."""
import json
import time
from pathlib import Path
import psutil
from model_extension import OUT
from score_multimodel import stream
def active():
    alive=set()
    for p in psutil.process_iter(['name']):
        if p.info['name'] not in ('dotnet.exe','python.exe','python3.exe'):continue
        try:
            args=p.cmdline()
            if '--child' in args and '--out' in args:alive.add(Path(args[args.index('--out')+1]).resolve())
            for a in args:
                if a.startswith('Engine.SupportDir='):alive.add(Path(a.split('=',1)[1]).resolve().parent)
        except (psutil.Error,OSError):pass
    return alive
def candidates():
    running=active()
    return {p.parent for folder in (OUT, OUT.parent/'recovery',OUT.parent/'service-recovery',OUT.parent/'endpoint-recovery') for p in folder.glob('*/manifest.json')
            if p.parent not in running and not (p.parent/'report.json').exists() and time.time()-p.stat().st_mtime>100}
def main():
    cand=candidates()
    if not cand:return
    time.sleep(12)
    for case in sorted(cand&candidates()):
        reg=json.loads((case/'manifest.json').read_text(encoding='utf8'))
        ev=list(stream(case,'events.jsonl'))
        states=[e for e in ev if e['kind']=='control_state']
        clocks=[e for e in ev if e['kind']=='clock']
        snap=states[-1] if states else {}
        live=case/'live.json'
        if live.exists():
            latest=json.loads(live.read_text(encoding='utf8'))
            if latest.get('tick',0)>snap.get('tick',0):snap=latest
        a,b=(clocks[0],clocks[-1]) if clocks else ({},{})
        dt=b.get('wall_s',0)-a.get('wall_s',0)
        tps=(b.get('tick',0)-a.get('tick',0))/dt if dt>0 else 0
        why='Collector and engine were both absent at two process checks. No terminal report was persisted. The scorer checks the engine log for a recorded native winner.'
        r=dict(status='infrastructure_interruption',summary_source='postmortem from last saved native observation',error=why,
               seed=reg['seed'],request_budget=reg['request_budget'],wake=reg['wake'],terminal=None,
               last_observed_tick=snap.get('tick'),military_outcome=snap.get('military_outcome'),clock=dict(observed_tps=tps),
               provider_usage={'disabled':True,'conservative_cost_cny':2} if 'deepseek' in case.name else None)
        with (case/'report.json').open('x',encoding='utf8') as f:json.dump(r,f,indent=2)
        marker=OUT.parent/'admissions'/(case.name+'.active')
        if marker.exists() and not any(folder.name==case.name for folder in active()):
            marker.rename(marker.with_suffix('.inactive-'+str(time.time_ns())))
        print(case.name,r['last_observed_tick'],flush=True)
if __name__=='__main__':main()
