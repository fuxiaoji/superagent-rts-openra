"""Two fresh starts against stock Rush. Run both arms at native speed to outcome or cap."""
import json, os, sys, time, subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from live_economy import OPTIONS
def main():
    src=Path(__file__).resolve().parent
    out=src.parent/'live-llm'/'crossfire'
    out.mkdir(exist_ok=True)
    games=[(97201,'Shared'),(97202,'Join'),(97201,'Join'),(97202,'Shared')]
    if not (out/'registration.json').exists(): (out/'registration.json').write_text(json.dumps(dict(games=games,opponent='stock Rush',
        map='Crossfire',execution='V5.2',review_period_ticks=750,game_wall_cap_s=1800,
        endpoint='native terminal win/loss or time cap, call counts, plan applications',
        preset_targets=OPTIONS,analysis='paired descriptive transfer; no ranking claim',
        role_wakes='same periodic public economic review, no hand-authored response'),indent=2))
    def play(idx,game):
        seed,arm=game
        dest=out/f'{seed}-{arm}'
        return subprocess.run([sys.executable,'-B',str(src/'live_match.py'),'--mode','scripted',
            '--architecture','scripted','--execution','v52','--scripts','off','--economic-arm',arm,
            '--seed',str(seed),'--port',str(34410+idx),'--max-seconds','1800','--out',str(dest)],
            stdout=(out/f'{seed}-{arm}.log').open('w'),stderr=subprocess.STDOUT).returncode
    with ThreadPoolExecutor(4) as workers:
        jobs=[]
        for i,g in enumerate(games):
            jobs.append(workers.submit(play,i,g))
            time.sleep(2)
        print([j.result() for j in jobs])
if __name__=='__main__':main()


