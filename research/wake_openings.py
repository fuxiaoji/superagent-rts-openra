"""Matched native opening, same resident policy. Only the next-review rule can change."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json,sys,subprocess,time
from live_wake import GUARDS
if __name__=='__main__':
    src=Path(__file__).resolve().parent
    out=src.parent/'live-llm'/'wake-openings'
    out.mkdir(exist_ok=False)
    schedules={97301:['Fixed','Event','Authored'],97302:['Authored','Event','Fixed']}
    (out/'registration.json').write_text(json.dumps(dict(orders=schedules,guards=GUARDS,horizon_ticks=4500,
        cap_calls=8,refractory_ticks=125,period_heartbeat=750,endpoint='first review request within 250 ticks '
        'of first positive supply, first refinery and second harvester. Report observed opportunities, calls and trigger provenance.',
        resident_policy='V5.2 unchanged in all arms; calls select a guard, only Authored installs it as a trigger.',
        engine_wall_cap_s=210,seed_unit='two matched starts, descriptive'),indent=2))
    def run(i,seed,order):
        for j,arm in enumerate(order):
            dest=out/f'{seed}-{arm}'
            with (out/f'{seed}-{arm}.log').open('w') as f:
                subprocess.run([sys.executable,'-B',str(src/'live_match.py'),'--mode','scripted',
                    '--architecture','scripted','--execution','v52','--scripts','off','--economic-arm',arm,
                    '--seed',str(seed),'--port',str(34500+3*i+j),'--max-seconds','210','--out',str(dest)],
                    stdout=f,stderr=subprocess.STDOUT)
    with ThreadPoolExecutor(2) as ex:
        futures=[ex.submit(run,i,s,order) for i,(s,order) in enumerate(schedules.items())]
        for future in futures:future.result()

