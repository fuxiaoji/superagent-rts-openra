"""One remaining call while civilian couriers already execute their standing route."""
import argparse
import csv
import json
import math
import random
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from shared_slot import BASE, collect, holds, read, write

OUT = BASE / "resident-slot"
CELLS = {"amber_circle": (-3,-3), "amber_square": (0,-3), "azure_circle": (3,-3),
         "azure_square": (-3,3), "jade_circle": (0,3), "jade_square": (3,3)}
COLORS = {"amber": "the shade of fossilized resin", "azure": "the blue hue of the clear sky",
          "jade": "the green gemstone traditionally carved into ornaments"}
SHAPES = {"circle": "a round boundary with no corners", "square": "four equal sides and four right angles"}
METHODS = ("point", "time_cdf", "moving", "marginal", "never", "always_shared")


def register():
    OUT.mkdir(exist_ok=True)
    path = OUT / "registration.json"
    if path.exists():
        return
    cases = []
    for i in range(80):
        seed = 918001 + i
        rng = random.Random(seed)
        old, alt1, alt2 = rng.sample(list(CELLS), 3)
        groups = {}
        for j, (g, alt, boards) in enumerate([("shared",alt1,"AB"),("single",alt2,"A")]):
            prior = .75 if (i >> j) & 1 else .25
            expected = old if rng.random() < prior else alt
            color, shape = expected.split("_")
            issuer = "depot" if g == "shared" else "post office"
            question = f"The {issuer} asks for the sign with {COLORS[color]} and {SHAPES[shape]}. Which label is it?"
            groups[g] = dict(alternate=alt, repeat_prior=prior, expected=expected, question=question,
                             roles=[dict(board=b, deadline=rng.randint(5,13), dwell=rng.randint(0,3)) for b in boards])
        order = ["shared", "single", "none"]
        rng.shuffle(order)
        cases.append(dict(seed=seed, old=old, groups=groups, order=order,
                          partition="calibration" if i < 16 else "test", load=("solo","paired")[(i//4)%2]))
    write(path, dict(registered_utc=datetime.now(timezone.utc).isoformat(), cases=cases,
        protocol="16 calibration and 64 fresh test seeds. All three couriers start for a standing waypoint at release. Two subscribe to one new message, the third to another. Group-level public manifest gives standing waypoint, alternate, and renewal probability (0.25 or 0.75); the scorer alone uses which label is actually requested. All methods operate above the opaque interpreter boundary. One slot means one selected question can return. Test both dispatches and no call from reset for every test seed, replay each newly acquired Qwen reply and actual service duration; clocks continue. Third courier uses an independent copy of board A. Primary: complete tasks in entire population under marginal vs moving gross expectation, difference per seed; 95% paired seed bootstrap stratified by two release classes and service load, 10000 draws. Count a task once on any timely continuous hold, including without a call. Other rules and subdivisions descriptive. Identical tie order earliest role deadline then group name. Marginal permits withholding only if both estimated increments are strictly negative. Wrong semantically returned labels retained, invalid completions have no usable answer. Acquisition infrastructure failures reported separately. Model gets all six labels with a deterministic grammar; calibration and evaluation use independent calls on a finite clue language. All deadlines and demand frequencies are experimental. Fixed 64 test cases, no interim policy selection. Travel model: octile distance times .70 seconds/cell plus .20 seconds; predicted position moves linearly to the standing goal. Execution workers see only registered native waypoint commands. Regenerate new physical traces only for acquisition interruption, retain ordinary deadline misses."))


def bank():
    from live_qwen import LiveQwen
    service = LiveQwen(OUT/"calls.jsonl", url="http://127.0.0.1:33219/v1/chat/completions", cache_prompt=False)
    def request(c, g):
        p = OUT/f"{c['seed']}-{g}-reply.json"
        if p.exists():
            return
        info = c["groups"][g]
        messages = [{"role":"system","content":"Interpret a civilian courier request. Select the sign matching BOTH clues."},
                    {"role":"user","content":info["question"]+" Available signs: "+", ".join(sorted(CELLS))}]
        call, label = service.choose(messages, sorted(CELLS), {"seed":c["seed"],"group":g})
        with service.lock:
            records = [json.loads(line) for line in service.path.read_text(encoding="utf-8").splitlines()]
        record = next(r for r in reversed(records) if r["call"]==call and r["context"]=={"seed":c["seed"],"group":g})
        write(p, dict(label=label, delay=record["finished"]-record["started"], id=record["reply"]["id"]))
    with ThreadPoolExecutor(2) as pool:
        for c in read(OUT/"registration.json")["cases"]:
            order = [g for g in c["order"] if g!="none"]
            if c["load"]=="solo":
                for g in order:
                    request(c,g)
            else:
                jobs=[pool.submit(request,c,g) for g in order]
                for job in jobs:
                    job.result()


def play(c, branch, env):
    info = c["groups"][branch]
    if branch!="none":
        record=OUT/f"{c['seed']}-{branch}-reply.json"
        deadline=time.monotonic()+900
        while not record.exists():
            if time.monotonic()>deadline:
                raise TimeoutError("Missing registered reply "+record.name)
            time.sleep(1)
        info=dict(info,**read(record))
    state = env.reset_episode()
    positions = state["positions"]
    trace = [[0, positions["A"], positions["B"]]]
    resident = [env.visit(b,c["old"]) for b in "AB"]
    replies = []
    horizon = max(r["deadline"] for g in ("single","shared") for r in c["groups"][g]["roles"])
    while trace[-1][0] <= horizon*25:
        s = env.observe()
        if s["tick"] <= trace[-1][0]:
            continue
        trace.append([s["tick"],s["positions"]["A"],s["positions"]["B"]])
        if branch!="none" and not replies and s["tick"] >= 25*info["delay"]:
            replies = [env.visit(r["board"],info["label"]) for r in info["roles"]]
    return dict(seed=c["seed"], branch=branch, cells=env.checkpoints, observations=trace,
                resident=resident, commands=replies, episode=env.episode_id, engine_start_tick=state["engine_tick"])


def prepared():
    cases = read(OUT/"registration.json")["cases"]
    for c in cases:
        for g in ("single","shared"):
            c["groups"][g].update(read(OUT/f"{c['seed']}-{g}-reply.json"))
        c["groups"]["none"]={"delay":0}
    return cases


def travel(a,b):
    x,y = sorted((abs(a[0]-b[0]),abs(a[1]-b[1])))
    return .20+.70*(y+(math.sqrt(2)-1)*x)


def predictions(c, sample):
    old = CELLS[c["old"]]
    origin = (0,0)
    old_time = travel(origin,old)
    scores = {k:{} for k in METHODS[:4]}
    for group in ("shared","single"):
        info = c["groups"][group]
        alt = CELLS[info["alternate"]]
        prior = info["repeat_prior"]
        values = {k:0.0 for k in scores}
        for r in info["roles"]:
            slack = r["deadline"]-r["dwell"]
            median = statistics.median(s for s,_ in sample)
            for delay, correct in sample:
                f = min(1,max(0,(delay-.20)/(old_time-.20)))
                pos = (old[0]*f,old[1]*f)
                for target,weight in ((old,prior),(alt,1-prior)):
                    values["point"] += weight*(median+travel(origin,target)<=slack)
                    values["time_cdf"] += weight*(delay+travel(origin,target)<=slack)
                    standing = int(target==old and old_time<=slack)
                    if target==old:
                        timely = standing if correct or old_time+r["dwell"]<=delay else 0
                    else:
                        timely = int(correct and delay+travel(pos,target)<=slack)
                    values["moving"] += weight*timely
                    values["marginal"] += weight*(timely-standing)
        for k in scores:
            scores[k][group] = values[k]/len(sample)
    choices={}
    for k,values in scores.items():
        choices[k] = min(values,key=lambda g:(-round(values[g],10),min(r["deadline"] for r in c["groups"][g]["roles"]),g))
    if max(scores["marginal"].values())<0:
        choices["marginal"]="none"
    return dict(choices,never="none",always_shared="shared")


def score():
    cases=prepared()
    ledger=[json.loads(x) for x in (OUT/"calls.jsonl").read_text().splitlines()]
    assert len({r["reply"]["id"] for r in ledger if "reply" in r})==160
    calibration={"solo":[],"paired":[]}
    rows=[]
    for c in cases:
        for g in ("shared","single"):
            info=c["groups"][g]
            raw=next(r for r in ledger if r.get("reply",{}).get("id")==info["id"])
            assert raw["context"]==dict(seed=c["seed"],group=g)
            assert info["label"]==raw["choice"] and info["delay"]==raw["finished"]-raw["started"]
            if c["partition"]=="calibration":
                calibration[c["load"]].append((info["delay"],info["label"]==info["expected"]))
        if c["partition"]=="calibration":
            continue
        traced={g:read(OUT/f"{c['seed']}-{g}.json") for g in c["order"]}
        for g,tr in traced.items():
            obs=tr["observations"]
            assert tr["branch"]==g and tr["seed"]==c["seed"] and obs[0]==[0,[8,8],[24,8]]
            assert len(tr["resident"])==2 and all(cmd["checkpoint"]==c["old"] and cmd["tick"]==0 for cmd in tr["resident"])
            assert all(a[0]<b[0] for a,b in zip(obs,obs[1:]))
            assert obs[-1][0]>25*max(r["deadline"] for name in ("shared","single") for r in c["groups"][name]["roles"])
            if g=="none":
                assert not tr["commands"]
            else:
                i=c["groups"][g]
                assert [cmd["role"] for cmd in tr["commands"]]==([r["board"] for r in i["roles"]] if obs[-1][0]>=25*i["delay"] else [])
                assert all(cmd["checkpoint"]==i["label"] and cmd["tick"]>=25*i["delay"] for cmd in tr["commands"])
        def count(g,b):
            tr=traced[b]
            return len(holds(c,g,tr["observations"],tr["cells"]))
        fallback={g:count(g,"none") for g in ("shared","single")}
        served={g:count(g,g) for g in ("shared","single")}
        outcome={"none":sum(fallback.values()),"shared":served["shared"]+fallback["single"],
                 "single":served["single"]+fallback["shared"]}
        choices=predictions(c,calibration[c["load"]])
        row=dict(seed=c["seed"],load=c["load"],p_shared=c["groups"]["shared"]["repeat_prior"],
                 p_single=c["groups"]["single"]["repeat_prior"],base_shared=fallback["shared"],
                 base_single=fallback["single"],served_shared=served["shared"],served_single=served["single"],
                 hindsight=max(outcome.values()),outcome_none=outcome["none"],
                 outcome_shared=outcome["shared"],outcome_single=outcome["single"])
        for m in METHODS:
            row[m]=outcome[choices[m]]
            row[m+"_choice"]=choices[m]
        rows.append(row)
    with (OUT/"decisions.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    strata={}
    for r in rows:
        strata.setdefault((r["load"],r["p_shared"],r["p_single"]),[]).append(r["marginal"]-r["moving"])
    rng=random.Random(918143)
    totals=sorted(sum(sum(rng.choices(a,k=len(a))) for a in strata.values())/len(rows) for _ in range(10000))
    delta=[r["marginal"]-r["moving"] for r in rows]
    summary=dict(test=len(rows),totals={m:sum(r[m] for r in rows) for m in (*METHODS,"hindsight")},
                 disagree=sum(r["marginal_choice"]!=r["moving_choice"] for r in rows),
                 positive=sum(d>0 for d in delta),negative=sum(d<0 for d in delta),
                 mean=statistics.mean(delta),interval=[totals[249],totals[9749]],
                 strata={str(k):sum(v) for k,v in strata.items()},
                 service={k:[round(statistics.median(v),3),round(max(v),3)] for k in calibration for v in
                          [[c["groups"][g]["delay"] for c in cases if c["partition"]=="test" and c["load"]==k for g in ("single","shared")]]},
                 correct=sum(c["groups"][g]["label"]==c["groups"][g]["expected"] for c in cases if c["partition"]=="test" for g in ("shared","single")))
    write(OUT/"summary.json",summary)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("cmd",choices=["register","bank","collect","score"])
    parser.add_argument("--engines",type=Path)
    args=parser.parse_args()
    if args.cmd=="collect":
        cases=[c for c in read(OUT/"registration.json")["cases"] if c["partition"]=="test"]
        for c in cases:
            c["groups"]["none"]={}
        collect(dict(cases=cases),args.engines,OUT,play)
    else:
        {"register":register,"bank":bank,"score":score}[args.cmd]()
