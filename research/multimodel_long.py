"""Secondary Go-model study, leaving the original registered transport immutable."""
import json,os,sys,time,subprocess,hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

def adapted():
    path=Path(__file__).with_name('multimodel_match.py')
    code=path.read_text(encoding='utf8')
    changes={'LIMIT=2048':'LIMIT=8192',
             "if ds:payload['thinking']={'type':'disabled'}":"if ds:payload['thinking']={'type':'disabled'}\n        else:payload['reasoning_effort']='low'",
             "else:headers['x-opencode-session']='ra-v9-'":"if not ds:headers['x-opencode-session']='ra-v9-long-'",
             'urlopen(req,timeout=70)':'urlopen(req,timeout=110)'}
    for old,new in changes.items():
        assert code.count(old)==1
        code=code.replace(old,new)
    ns=dict(__name__='long_adapter',__file__=str(path))
    exec(compile(code,str(path),'exec'),ns)
    return ns['main']()
def launch(root):
    root.mkdir(parents=True,exist_ok=False)
    src=Path(__file__).resolve()
    seeds=[97701,97702,97703];models=['glm-5.3-flash','minimax-m3.1-flash']
    jobs=[(s,models[(i+j)%2]) for j in range(2) for i,s in enumerate(seeds)]
    (root/'registration.json').write_text(json.dumps(dict(seeds=seeds,arms=models,launch_order=jobs,
        reason='During the initial study many replies exhausted the output budget before returning any program. '
        'Registered after observing truncation and logistics probes, before natural outcomes.',
        same='same three full-match starts and all V9 role prompts and game settings; 60 requests',
        changes='8192 maximum output tokens, reasoning_effort low, 110s service timeout; separate provider session',
        endpoint='native full-match winner or time cap at 3000s; generated program installations, truncation and accepted answers',
        comparison='secondary configuration sensitivity, not a common-budget ranking against DeepSeek',
        source_sha=hashlib.sha256(src.read_bytes()).hexdigest()),indent=2))
    def play(i,seed,model):
        dest=root/f'{seed}-{model}';env=dict(os.environ,RA_STUDY_MODEL=model)
        cmd=[sys.executable,'-B',str(src),'--child','--mode','deepseek','--architecture','multi','--execution','v9',
             '--task-code','--scripts','on','--wake','program','--authority','macro','--workers','3','--max-requests','60',
             '--opponent','rush','--map','crossfire.oramap','--seed',str(seed),'--port',str(35300+i),'--max-seconds','3000','--out',str(dest)]
        with (root/(dest.name+'.log')).open('w') as f:res=subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT)
        print(dest.name,res.returncode,flush=True)
    with ThreadPoolExecutor(6) as pool:
        fs=[]
        for i,(s,m) in enumerate(jobs):
            fs.append(pool.submit(play,i,s,m));time.sleep(2)
        for f in fs:f.result()
if __name__=='__main__':
    if '--child' in sys.argv:
        sys.argv.remove('--child')
        dest=Path(sys.argv[sys.argv.index('--out')+1]).resolve()
        if dest.parent.parent.name=='model-extension':
            from match_admission import admit
            with admit(dest,dest.parent.parent) as granted:
                if granted:sys.exit(adapted())
            sys.exit(0)
        sys.exit(adapted())
    launch(Path(sys.argv[1]).resolve())

