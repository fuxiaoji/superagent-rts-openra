"""Additional reference registered after the online arms started, before terminal outcomes."""
import json, subprocess, sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
if __name__=='__main__':
    src=Path(__file__).resolve().parent
    out=src.parent/'live-llm'/'crossfire'
    with (out/'resident-registration.json').open('x') as f:
        json.dump(dict(seeds=[97201,97202],arm='Resident',economic_calls=0,max_seconds=1800,
            purpose='same V5.2 comparator with its original economic settings',
            timing='additional reference specified after online arms began, before scores'),f)
    def play(i):
        seed=97201+i
        with (out/f'{seed}-Resident.log').open('w') as f:
            return subprocess.run([sys.executable,'-B',str(src/'live_match.py'),'--mode','scripted',
                '--architecture','scripted','--execution','v52','--scripts','off','--economic-arm','Resident',
                '--seed',str(seed),'--port',str(34420+i),'--max-seconds','1800','--out',str(out/f'{seed}-Resident')],
                stdout=f,stderr=subprocess.STDOUT).returncode
    with ThreadPoolExecutor(2) as ex:print(list(ex.map(play,[0,1])))

