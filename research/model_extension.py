"""Run the registered native backend, wake, request-limit and worker comparisons."""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'multi-model/model-extension/paired'
SEEDS=list(range(880301,880325))
TEN=SEEDS[::4]+[880303,880311,880315,880323]
EIGHT=SEEDS[::3]
DS='deepseek-flash'
MINI='minimax-m3.1-flash'
GLM='glm-5.3-flash'
# model, request ceiling, worker count, wake, first port, per-seed spacing
CONDITIONS={
    DS:(DS,60,3,'program',37500,5),
    MINI:(MINI,60,3,'program',37501,5),
    'resident':('resident',60,3,'program',37502,5),
    'glm-cap30':(GLM,30,3,'program',37503,5),
    'glm-cap120':(GLM,120,3,'program',37504,5),
    'glm-cap60':(GLM,60,3,'program',37950,1),
    'glm-oneworker':(GLM,60,1,'program',38250,1),
    'minimax-periodic':(MINI,60,3,'periodic',38700,2),
    'minimax-event':(MINI,60,3,'event',38701,2),
}

def record(name,games,note):
    dest=OUT/name
    if dest.exists():return
    keys=sorted({k for _,k in games})
    reg=dict(games=games,design=note,map='Crossfire',opponent='stock Rush',seat='Multi1',
             conditions={k:dict(model=CONDITIONS[k][0],max_requests=CONDITIONS[k][1],workers=CONDITIONS[k][2],wake=CONDITIONS[k][3]) for k in keys},
             native_limit_s=3000,setting='Resident V9, stock rules, 8192 max output tokens per call. Go uses low reasoning and DeepSeek disables thinking. Errors retain the game and its endpoint.',deepseek_ceiling_per_game_cny=2)
    dest.write_text(json.dumps(reg,indent=2),encoding='utf8')

def play(game,output=None):
    seed,condition=game
    model,limit,workers,wake,base,spacing=CONDITIONS[condition]
    port=base+(seed-SEEDS[0])*spacing
    output=OUT if output is None else output
    if output!=OUT:port+=2200
    dest=output/f'{seed}-{condition}'
    if dest.exists():return
    native=Path(os.environ['OPENRA_RESEARCH_ROOT'])
    source=native/'artifacts/red_alert/g0/20261111-native/source'
    python=source.parent/'venv/Scripts/python.exe'
    env=dict(os.environ,GIT_CONFIG_COUNT='2',GIT_CONFIG_KEY_0='safe.directory',
             GIT_CONFIG_VALUE_0=source.as_posix(),GIT_CONFIG_KEY_1='safe.directory',
             GIT_CONFIG_VALUE_1=(source/'OpenRA').as_posix(),RA_STUDY_MODEL=model,
             RA_DS_CAP_CNY='2',PYTHONPATH=str(native))
    resident=model=='resident'
    cmd=[str(python),'-B',str(ROOT/'research/multimodel_long.py'),'--child',
         '--mode','scripted' if resident else 'deepseek','--architecture','scripted' if resident else 'multi',
         '--execution','v9','--task-code','--scripts','on','--wake',wake,'--authority','macro',
         '--workers',str(workers),'--max-requests',str(limit),'--opponent','rush','--map','crossfire.oramap',
         '--seed',str(seed),'--port',str(port),'--max-seconds','3000','--out',str(dest)]
    with (output/(dest.name+'.log')).open('w') as log:
        rec=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,env=env)
    print(dest.name,rec.returncode,flush=True)

def main():
    p=argparse.ArgumentParser()
    g=p.add_mutually_exclusive_group()
    g.add_argument('--budget-jobs',action='store_true')
    g.add_argument('--repeat60',action='store_true');g.add_argument('--single-worker',action='store_true')
    g.add_argument('--minimax-wakes',action='store_true');g.add_argument('--extra-seed',type=int)
    g.add_argument('--resume-registered',action='store_true')
    g.add_argument('--endpoint-completion',action='store_true')
    args=p.parse_args();OUT.mkdir(parents=True,exist_ok=True)
    if args.endpoint_completion:
        folder=OUT.parent/'endpoint-recovery'
        for job in json.loads((folder/'route-registration.json').read_text(encoding='utf8'))['games']:
            play(job,folder)
        return
    if args.extra_seed:
        if args.extra_seed not in SEEDS or args.extra_seed in TEN:raise ValueError('expected a registered extension seed')
        play((args.extra_seed,DS));return
    if args.resume_registered:
        def registered(name):return json.loads((OUT/name).read_text(encoding='utf8'))
        games=registered('registration.json')['games']
        for s in registered('budget-registration.json')['seeds']:
            games.extend((s,k) for k in ('glm-cap30','glm-cap120'))
        for name in ('repeat60-registration.json','oneworker-registration.json','minimax-wakes-registration.json'):
            games.extend(registered(name)['games'])
        games=[(s,k) for s,k in games if not (OUT/f'{s}-{k}').exists()]
        parallel=5
    elif args.budget_jobs:
        games=[(s,k) for s in EIGHT for k in ['glm-cap30','glm-cap120']]
        parallel=6
    elif args.repeat60 or args.single_worker:
        key='glm-oneworker' if args.single_worker else 'glm-cap60'
        games=[(s,key) for s in EIGHT];parallel=2 if args.single_worker else 4
        name='oneworker-registration.json' if args.single_worker else 'repeat60-registration.json'
        record(name,games,'Same-day controls for the 30/60/120 call study, one or three workers at 60 calls.')
    elif args.minimax_wakes:
        games=[(s,'minimax-'+arm) for i,s in enumerate(EIGHT) for arm in (('periodic','event') if i%2==0 else ('event','periodic'))]
        parallel=4;record('minimax-wakes-registration.json',games,'Use the same eight MiniMax autonomous starts. Alternate baseline order across seeds.')
    else:
        games=[]
        for i,s in enumerate(SEEDS):
            if s in TEN:games.append((s,DS))
            games.extend((s,k) for k in ([MINI,'resident'] if i%2==0 else ['resident',MINI]))
        record('registration.json',games,'Every fourth seed plus four interleaved seeds for DeepSeek. All 24 for MiniMax and resident. Prior GLM outcomes known.')
        changes=[(s,k) for s in EIGHT for k in ['glm-cap30','glm-cap120']]
        budget=OUT/'budget-registration.json'
        if not budget.exists():budget.write_text(json.dumps(dict(seeds=EIGHT,caps=[30,60,120],model=GLM,games=changes),indent=2))
        games.extend(changes);parallel=14
    with ThreadPoolExecutor(parallel) as pool:
        jobs=[]
        for i,job in enumerate(games):
            jobs.append(pool.submit(play,job))
            if i<parallel:time.sleep(1)
        for job in jobs:job.result()
if __name__=='__main__':main()
