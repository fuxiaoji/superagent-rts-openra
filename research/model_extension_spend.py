"""Recycle unused reservations across further fixed-order paired seeds under the same CNY 20 cap."""
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from model_extension import OUT
CAP=20.0-0.43  # Reserved for the matched 48-prompt backend study.
PER_GAME=2.0
def read(p):return json.loads(p.read_text(encoding='utf8'))
def main():
    base=[s for s,m in read(OUT/'registration.json')['games'] if m=='deepseek-flash']
    candidates=[s for s in range(880301,880325) if s not in base]
    random.Random(20261123).shuffle(candidates)
    path=OUT/'spend-registration.json'
    if not path.exists():path.write_text(json.dumps(dict(first=base,candidates=candidates,cap_cny=CAP,per_game_cny=PER_GAME,rule='Reserve 2 CNY for each unclosed match. Reuse a released reservation only after provider accounting closes. Admit additional starts in the fixed shuffled order until remaining upper-bound funds cannot admit another full match. No use of outcomes for admission. The original ten are the fixed primary DeepSeek block.',started=[]),indent=2))
    reg=read(path)
    handles={}
    while True:
        seeds=base+reg['started']
        charged=0.;pending=0
        for s in seeds:
            rep=OUT/f'{s}-deepseek-flash'/'report.json'
            if not rep.exists():pending+=1;continue
            u=read(rep).get('provider_usage') or {}
            if 'conservative_cost_cny' not in u:charged+=PER_GAME
            else:charged+=u['conservative_cost_cny']
        holding=charged+PER_GAME*pending
        assert holding<=CAP+1e-4
        left=[s for s in candidates if s not in reg['started']]
        active=sum(p.poll() is None for p in handles.values())
        if left and holding+PER_GAME<=CAP and active<3:
            s=left[0];reg['started'].append(s);path.write_text(json.dumps(reg,indent=2))
            handles[s]=subprocess.Popen([sys.executable,'-B',str(Path(__file__).with_name('model_extension.py')),'--extra-seed',str(s)])
            continue
        if not pending and not active:
            reg['upper_charged_cny']=charged;reg['remaining_upper_budget_cny']=CAP-charged
            path.write_text(json.dumps(reg,indent=2));print(reg['started'],charged,flush=True);return
        time.sleep(12)
if __name__=='__main__':main()
