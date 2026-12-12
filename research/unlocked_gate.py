"""Paired native economic-authority study. Only collection needs the OpenRA runtime."""
import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import online_gate_recovery as prior
from shared_slot import BASE, read, write

OUT=BASE/"unlocked-gate"
ARMS=("StrictWait","StrictRefresh")
MAPS=prior.MAPS
SOURCES=(("932805-Usual",11635),("932808-Usual",10845))
END,CAP,GRACE=75000,48,750
PILOT_END=500

def utc():
    return datetime.now(timezone.utc).isoformat()

def raw():
    return Path(os.environ["OPENRA_UNLOCKED_RUNS"]).resolve()

def digest(path):
    with path.open("rb") as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(1048576),b""):h.update(block)
        return h.hexdigest()

def prep():
    OUT.mkdir(parents=True,exist_ok=True)
    root=Path(os.environ["OPENRA_RESEARCH_ROOT"])
    sys.path.insert(0,str(root/"scripts/red_alert"))
    from prepare_decision_slices import Terrain
    engine=root/"artifacts/red_alert/g0/20261111-native/source/OpenRA"
    for mapname,(run,tick) in zip(MAPS,SOURCES):
        source=prior.OUT/"runs"/run/"legal-observations.jsonl.gz"
        v=next(r["view"] for r in prior.records(source) if r["tick"]==tick)
        source_map=engine/"mods/ra/maps"/mapname
        with zipfile.ZipFile(source_map) as z:
            yaml=z.read("map.yaml").decode()
            binary=z.read("map.bin")
        tile=re.search(r"^Tileset: (\w+)",yaml,re.M)[1].lower()
        land=Terrain(binary,(engine/f"mods/ra/tilesets/{tile}.yaml").read_text(encoding="utf8"))
        left,top,width,height=map(int,re.search(r"^Bounds: (.+)",yaml,re.M)[1].split(","))
        spawns=[]
        occ=set()
        for kind,x,y in re.findall(r"\n\t\w+: ([\w.]+)\n(?:\t\t(?!Location:)[^\n]*\n)*\t\tLocation: (\d+),(\d+)",yaml):
            x,y=int(x),int(y)
            if kind=="mpspawn":spawns.append((x,y))
            else:occ.add((x,y))
        assert len(spawns)==2
        fact=next(b for b in v["buildings"] if b["type"]=="fact")
        spawns.sort(key=lambda p:abs(p[0]-fact["cell_x"])+abs(p[1]-fact["cell_y"]))
        a,b=spawns
        # Choose nearest paired legal placement to the original own-side asset; deployments have a small base radius.
        rosters=[]
        allowed={(x,y) for x in range(left+1,left+width-1) for y in range(top+1,top+height-1)
                 if land.kind(x,y) in ("Clear","Road","Rough","Beach")}
        types={"fact":(3,3),"proc":(3,4),"weap":(3,3),"fix":(3,3),"dome":(2,2),"powr":(2,2),"tent":(2,2),"gun":(1,1),"pbox":(1,1)}
        for group in ("buildings","units"):
            for item in sorted(v[group],key=lambda j:(j["type"]!="fact",j["type"],j["actor_id"])):
                kind=item["type"]
                w,h=types[kind] if group=="buildings" else (1,1)
                desired=(max(a[0]-11,min(a[0]+11,item["cell_x"])),max(a[1]-11,min(a[1]+11,item["cell_y"])))
                candidates=sorted(allowed,key=lambda p:(abs(p[0]-desired[0])+abs(p[1]-desired[1]),p))
                for x,y in candidates:
                    xx,yy=a[0]+b[0]-x-(w-1),a[1]+b[1]-y-(h-1)
                    if (x-a[0])**2+(y-a[1])**2>=(x-b[0])**2+(y-b[1])**2:continue
                    cs={(u+i,z+j) for u,z in ((x,y),(xx,yy)) for i in range(w) for j in range(h)}
                    if cs<=allowed and not cs&occ:
                        occ|=cs
                        rosters.append(dict(kind=kind,group=group,own=[x,y],opponent=[xx,yy]))
                        break
                else:raise ValueError((kind,desired))
        write(OUT/(mapname+".fixture.json"),dict(map=mapname,source=run,tick=tick,source_observations_sha256=digest(source),
              stock_map_sha256=digest(source_map),spawns=spawns,roster=rosters))
    write(OUT/"pilot-protocol.json",dict(utc=utc(),seeds=[935990,935991],end=PILOT_END,calls=0,
        criterion="On each map the genuinely evaluated V9 authority flag becomes true and a live observation is present through the pilot horizon."))

def fixture(support,engine,mapname):
    if os.environ.get("OPENRA_UNLOCKED_COLD")=="1":return mapname
    spec=read(OUT/(mapname+".fixture.json"))
    original=engine/"mods/ra/maps"/mapname
    assert digest(original)==spec["stock_map_sha256"]
    folder=support/"maps/ra/{DEV_VERSION}"
    folder.mkdir(parents=True,exist_ok=True)
    name="unlocked-"+mapname
    actors=[]
    for i,unit in enumerate(spec["roster"]):
        for owner,place in (("Multi1","own"),("Multi0","opponent")):
            x,y=unit[place]
            actors.append(f"\tPrep{i}{owner}: {unit['kind']}\n\t\tOwner: {owner}\n\t\tLocation: {x},{y}\n")
            if unit["kind"]=="proc":actors.append("\t\tFreeActor: False\n")
    with zipfile.ZipFile(original) as src,zipfile.ZipFile(folder/name,"w",zipfile.ZIP_DEFLATED) as dst:
        for key in src.namelist():
            data=src.read(key)
            if key=="map.yaml":data=data.rstrip()+b"\n"+"".join(actors).encode()+b"\nRules: unlocked-start.yaml\n"
            dst.writestr(key,data)
        dst.writestr("unlocked-start.yaml","World:\n\t-SpawnStartingUnits:\n")
    return name

def install():
    prior.START=0
    gate=prior.gate
    def gated(co,request,plans,tick):
        active=getattr(co,"_unlocked_trial_tick",None)
        if active is None or tick<active+GRACE or request["task_version"]==1:
            audit=prior.OLD_AUDIT(co,request,plans,tick)
            if audit:audit.update(unlocked=bool(co._economy_unlocked),block=False)
            return audit
        return gate(co,request,plans,tick)
    prior.gate=gated
    prior.install()
    from research.red_alert.programmable_command_v9 import ProgrammableCoordinatorV9 as V9
    wrapped=V9.due_roles
    def due(co,now):
        roles=wrapped(co,now)
        if not co._economy_unlocked:return []
        if getattr(co,"_unlocked_trial_tick",None) is None:
            co._unlocked_trial_tick=co.view["tick"]
            co._record(dict(kind="unlocked_trial_start",tick=co.view["tick"],strategy_version=co.strategy_version))
        if os.environ.get("OPENRA_UNLOCKED_PILOT")=="1":return []
        if co.view["tick"]<co._unlocked_trial_tick+125:return []
        if co.view["tick"]<co._unlocked_trial_tick+GRACE:
            return [role for role in roles if not co.roles[role]["version"]]
        return roles
    V9.due_roles=due

def child():
    import multimodel_match as mm
    install()
    src=Path(mm.__file__).read_text(encoding="utf8")
    horizon=int(os.environ.get("OPENRA_UNLOCKED_END",END))
    stop=("                if obs.tick>="+str(horizon)+" and not obs.done:\n"
          "                    report['status']='registered_horizon'\n                    break\n                if obs.done:")
    patch=("    edits['                if obs.done:']=stop_line\n"
           "    edits[\"        command = ['dotnet'\"]=\"        args.map=fixture(support,engine,args.map)\\n        command = ['dotnet'\"\n")
    mods={"LIMIT=2048":"LIMIT=8192","urlopen(req,timeout=70)":"urlopen(req,timeout=110)",
          "        body=json.dumps(payload":"        payload['reasoning_effort']='low'\n        body=json.dumps(payload",
          "    base=Path(__file__).resolve().parents[1]/'multi-model'":"    base=raw_root",
          "    for old,new in edits.items()":patch+"    for old,new in edits.items()",
          "study_dir=base,MatchProvider=MatchProvider)":"study_dir=base,MatchProvider=MatchProvider,fixture=fixture)"}
    for old,new in mods.items():
        assert src.count(old)==1,old
        src=src.replace(old,new)
    ns=dict(__name__="mature_glm",__file__=mm.__file__,raw_root=raw(),stop_line=stop,fixture=fixture)
    exec(compile(src,mm.__file__,"exec"),ns)
    sys.argv.pop(1)
    return ns["main"]()

def run_one(seed,arm,mapname,port,*,pilot=False,cold=False,horizon=END,cap=CAP):
    folder=raw()
    folder.mkdir(parents=True,exist_ok=True)
    name=("pilot-" if pilot else "")+f"{seed}-{arm}"
    dest=folder/name
    if dest.exists():raise FileExistsError(f"Preserving prior attempt: {dest}")
    cmd=[sys.executable,"-B",str(Path(__file__).resolve()),"child","--mode","deepseek","--architecture","multi",
         "--execution","v9","--task-code","--scripts","on","--wake","program","--authority","macro",
         "--workers","3","--max-requests",str(cap),"--opponent","rush","--map",mapname,"--seed",str(seed),
         "--port",str(port),"--max-seconds",str(horizon//25+180),"--out",str(dest)]
    with (folder/(name+".log")).open("a") as log:
        process=subprocess.run(cmd,env=dict(os.environ,RA_STUDY_MODEL="glm-5.3-flash",ONLINE_GATE_ARM=arm,
            OPENRA_UNLOCKED_PILOT=str(int(pilot)),OPENRA_UNLOCKED_COLD=str(int(cold)),OPENRA_UNLOCKED_END=str(horizon)),
            stdout=log,stderr=subprocess.STDOUT)
    return dict(id=name,returncode=process.returncode,has_report=(dest/"report.json").exists())

def pilots():
    with ThreadPoolExecutor(2) as pool:
        fs=[pool.submit(run_one,935990+i,"StrictWait",m,44720+i,pilot=True,horizon=PILOT_END) for i,m in enumerate(MAPS)]
        print([f.result() for f in fs],flush=True)


def register():
    regfile=OUT/"registration.json"
    if regfile.exists():raise FileExistsError(regfile)
    pilots=[]
    for i,m in enumerate(MAPS):
        run=f"pilot-{935990+i}-StrictWait"
        folder=raw()/run
        report=read(folder/"report.json")
        events=list(prior.records(folder/"events.jsonl"))
        starts=[e for e in events if e["kind"]=="unlocked_trial_start"]
        obs=next(prior.records(folder/"legal-observations.jsonl.gz"))
        assert len(starts)==1 and report["status"]=="registered_horizon" and report["last_observed_tick"]==PILOT_END
        assert not any(e["kind"]=="model_request" for e in events)
        spec=read(OUT/(m+".fixture.json"))
        census={k:dict(collections.Counter(x["type"] for x in obs["view"][k])) for k in ("units","buildings")}
        expected={k:dict(collections.Counter(x["kind"] for x in spec["roster"] if x["group"]==k)) for k in census}
        pilots.append(dict(run=run,map=m,unlock_tick=starts[0]["tick"],first_tick=obs["tick"],first_census=census,
            fixture_census=expected,matches_roster=expected==census,last_tick=PILOT_END,model_calls=0,report_sha256=digest(folder/"report.json"),
            map_sha256=digest(next((folder/"support").rglob("unlocked-*.oramap")))))
    write(OUT/"pilots.json",pilots)
    rng=random.Random(936651)
    orders={}
    for m in MAPS:
        order=[list(ARMS),list(reversed(ARMS))]*6
        rng.shuffle(order)
        orders[m]=order
    cases=[dict(seed=936601+i,map=MAPS[i%2],order=orders[MAPS[i%2]][i//2]) for i in range(24)]
    write(regfile,dict(utc=utc(),suite="unlocked-gate",cases=cases,arms=ARMS,cap=CAP,workers=3,end=END,grace=GRACE,
        model="glm-5.3-flash",limit_tokens=8192,design="24 new independent matched seed pairs (12 per stock map geometry). Same native rush opponent. Constructed mature initial inventory copied from the first observed V9 unlock of a previous game per map; identical stock actor roster for both sides on reflected legal deployments, using stock prices, combat, economy and conquest. Fresh full-health actors and ordinary initial cash, empty queues, RNG, positions and opponents are not an original midgame save. Native economy flag determined by original V9, never forced. Zero model admissions until real unlock; then an additional common 125-tick resident-only warm-up. Until unlock+750 only initial tasks can be admitted. Every role first task is ordinarily accepted subject to original validation even when late. Thereafter each otherwise-valid downstream reply whose request strategy version is stale is discarded. Wait uses normal scheduling; Refresh coalesces to one immediate request per role/current version. All other prompting and limits identical; independent actual responses and clocks may already differ before the first rejection. Online trajectory policy comparison with independent post-warm-up draws. 48 shared requests per game across 3 workers per arm, low reasoning, temperature zero. Budget exhaustion leaves resident controller running until original conquest result or 75000 ticks (50 game minutes); administrative wall cap 3180s. Preserve all errors; failed outcomes never silently replaced. No DeepSeek and no additional paid route.",
        primary="All 24 seed pairs, equally weighted (12 per map). Rank confirmed native win over alive at registered horizon over native loss. For two equal native terminal classes score tie; two horizon survivors compare exact same-tick native military.assets_value, ties retained. Unknown winner, missing terminal/horizon or missing indispensable horizon assets = unknown. Report favorable/unfavorable/tied/unknown for all 24; exact two-sided binomial sign test on informative non-ties, unknown bounded both directions for net /24; no imputation. Native victory alone is separately reported with complete denominator, as are paired map-specific results. Secondary p-values descriptive.",
        secondary="Verify warm-up legal-state digest, unlock ticks, calls before unlock and pre-first-gate divergence per arm; report readmitted, accepted, installed and sampled programs per native rejection, identifiable logistics plan changes and native submissions, queue/inventory evidence, money and assets at common 10-minute checkpoint and last exact native observation, timing and token receipts. Distinguish request issue, returned JSON, accepted macro, code installation, observed code execution, submitted commands and physical completion. Keep draws, no rejections, budget exhaustion and technical failures in the assigned cohort. Natural storm/death reasons, optional same-class conditional holdings do not replace primary.",
        fixtures={m:digest(OUT/(m+".fixture.json")) for m in MAPS},program_sha256_at_registration=digest(Path(__file__)),
        pilot_file="pilots.json",raw_root_env="OPENRA_UNLOCKED_RUNS",launch_order="Within-map balanced randomly predetermined paired slot order; up to 12 live native matches in first planned wave; normally fill slots as games finish."))

def run():
    reg=read(OUT/"registration.json")
    jobs=[(c,a) for c in reg["cases"] for a in c["order"]]
    raw().mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(12) as pool:
        fs=[]
        for i,(c,a) in enumerate(jobs):
            fs.append(pool.submit(run_one,c["seed"],a,c["map"],44820+i))
            time.sleep(.6)
        for f in fs: print(json.dumps(f.result()),flush=True)
if __name__=="__main__":
    if sys.argv[1]=="child":sys.exit(child())
    globals()[sys.argv[1]]()


