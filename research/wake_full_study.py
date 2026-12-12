"""Matched native full games with the existing three V9 wake policies."""
import argparse
import itertools
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'multi-model' / 'wake-full'
ARMS = ('periodic', 'event', 'program')
MODEL = 'glm-5.3-flash'

def register():
    OUT.mkdir(exist_ok=False)
    orders = list(itertools.permutations(ARMS))
    games = [(880301+i, arm) for i in range(24) for arm in orders[i % 6]]
    reg = dict(model=MODEL, seeds=list(range(880301,880325)), games=games,
        map='Crossfire', opponent='stock Rush', player='Multi1', executor='V9',
        budget=dict(calls=60,workers=3,output_tokens=8192,effort='low',timeout_s=110,horizon_wall_s=3000),
        fixed_seconds=dict(strategy=90,logistics=45,tactics=30), heartbeat_seconds=120,
        refractory_seconds=dict(strategy=30,logistics=15,tactics=12),
        event='Native public event and dirty-role scheduler with 120-second heartbeat. Rejections and errors can mark the role dirty.',
        program='A model-written role wake signal, with the same heartbeat and cooldown.',
        controls='All arms have the same model, initial resident policy, execution permissions, prompts except current policy and state, three workers and maximum calls. All arms can install decision programs.',
        design='24 fresh seeds crossed with all three arms. Rotate through all six launch orders four times. Do not pool with older experiments.',
        endpoint='Native Multi1 win before the 3000-s cap. Retain all scheduled starts. A timeout or interruption is a nonwin for this endpoint and is shown separately from losses.',
        tests='Paired exact two-sided McNemar for program versus periodic and program versus event. Holm correction over two contrasts. Report event versus periodic descriptively.',
        secondary='Calls used, accepted plans, installed programs, wake reasons, native time, provider allowance and incremental cost.',
        transport='Existing 8k low-effort Go configuration. New conversation per seed, arm and role. No plan changes or credit purchases.')
    (OUT/'registration.json').write_text(json.dumps(reg,indent=2),encoding='utf8')

def launch():
    reg=json.loads((OUT/'registration.json').read_text())
    endpoint=ROOT/'research'/'multimodel_long.py'
    env=dict(os.environ,RA_STUDY_MODEL=MODEL)
    def play(job):
        index,(seed,arm)=job
        dest=OUT/f'{seed}-{arm}'
        if (dest/'report.json').exists():return
        cmd=[sys.executable,'-B',str(endpoint),'--child','--mode','deepseek','--architecture','multi',
             '--execution','v9','--task-code','--scripts','on','--wake',arm,'--authority','macro','--workers','3',
             '--max-requests','60','--opponent','rush','--map','crossfire.oramap','--seed',str(seed),
             '--port',str(36100+index),'--max-seconds','3000','--out',str(dest)]
        with (OUT/(dest.name+'.log')).open('w') as log:
            result=subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
        print(dest.name,result.returncode,flush=True)
    with ThreadPoolExecutor(18) as workers:
        jobs=[]
        for index,game in enumerate(reg['games']):
            jobs.append(workers.submit(play,(index,game)))
            time.sleep(1.5 if index<18 else 0)
        for job in jobs:job.result()

if __name__=='__main__':
    if '--register' in sys.argv:register()
    launch()

