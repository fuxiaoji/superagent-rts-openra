"""Prospective full-match, paired model substitution using the same native RA game."""
import argparse,hashlib,json,os,subprocess,sys,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from multimodel_match import SERVICES,LIMIT

def main():
    p=argparse.ArgumentParser();p.add_argument('out',type=Path);a=p.parse_args()
    out=a.out.resolve();out.mkdir(parents=True,exist_ok=False)
    src=Path(__file__).resolve().parent;repo=Path(os.environ['OPENRA_RESEARCH_ROOT'])
    seeds=[97701,97702,97703];arms=list(SERVICES)+['resident']
    jobs=[(seed,arms[(j+i)%4]) for j in range(4) for i,seed in enumerate(seeds)]
    reg=dict(seeds=seeds,arms=arms,launch_order=jobs,mode='three asynchronous roles, model-written Python and program wake; per-game reset',
        map='Crossfire, Multi1, stock Rush Multi0',execution='v9',calls_per_game=60,max_output_tokens=LIMIT,workers=3,
        time_cap_wall_s=3000,clock='native nominal 25 TPS',endpoint='native terminal win loss or time cap; engine audit resolves missing terminal observation',
        secondary=['accepted role outputs','program-triggered dispatch','native units and structures lost','calls and latency from service records'],
        matched='same legal observations/interface, executor, prompts, request/output limits and map seed; asynchronous timing may diverge',
        inference='temperature zero, requested JSON; DeepSeek thinking disabled, Go uses model defaults; native model latency counts',
        stop='six consecutive call failures or service denial disables new dispatch; resident continues to same game horizon',
        costing='DeepSeek per-game 3.8 CNY ceiling with conservative token rates; Go uses the existing subscription',
        analysis='show all seeds, no win-rate ranking from three starts. Elapsed cap is not a natural draw.',
        launcher_sha256=hashlib.sha256((repo/'scripts/red_alert/run_research_game.py').read_bytes()).hexdigest(),
        transport_sha256=hashlib.sha256((src/'multimodel_match.py').read_bytes()).hexdigest())
    (out/'registration.json').write_text(json.dumps(reg,indent=2))
    def play(idx,seed,arm):
        env=dict(os.environ,RA_STUDY_MODEL=arm)
        mode,arch=('scripted','scripted') if arm=='resident' else ('deepseek','multi')
        dest=out/f'{seed}-{arm}'
        command=[sys.executable,'-B',str(src/'multimodel_match.py'),'--mode',mode,'--architecture',arch,
            '--execution','v9','--task-code','--scripts','on','--wake','program','--authority','macro',
            '--workers','3','--max-requests','60','--opponent','rush','--map','crossfire.oramap',
            '--seed',str(seed),'--port',str(35100+idx),'--max-seconds','3000','--out',str(dest)]
        with (out/f'{dest.name}.log').open('w') as log:
            code=subprocess.run(command,env=env,stdout=log,stderr=subprocess.STDOUT).returncode
        print(dest.name,code,flush=True)
    with ThreadPoolExecutor(12) as ex:
        futures=[]
        for idx,(seed,arm) in enumerate(jobs):
            futures.append(ex.submit(play,idx,seed,arm));time.sleep(2)
        for f in futures:f.result()
if __name__=='__main__':main()

