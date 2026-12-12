"""A three-role online dispatch team on two independently actuated native civilian boards."""
import os
import csv
import hashlib
import json
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from live_qwen import LiveQwen
from resident_slot import CELLS,COLORS,SHAPES
from shared_slot import BASE,collect,read,write

BACKEND=os.environ.get("HANDOFF_BACKEND","qwen")
OUT=BASE/("agent-handoff" if BACKEND=="qwen" else "agent-handoff-"+BACKEND)
ARMS=("TeamAsync","MaskedAsync","TeamSerial","MaskedSerial","PooledAsync","CentralBatch","Rule")
TICKETS=("birch","cedar")
ROLES=("A","B")
SIGNS=tuple(CELLS)
PAIRS=[a+"|"+b for a in SIGNS for b in SIGNS]
SERVICE="http://127.0.0.1:{}/v1/chat/completions"


def register():
    path=OUT/"registration.json"
    if path.exists():return
    OUT.mkdir(exist_ok=True)
    cases=[]
    for k in range(12 if BACKEND=="qwen" else 8):
        rng=random.Random(925100+k)
        sheets={}
        for role in ROLES:
            dest=rng.sample(SIGNS,2)
            sheets[role]=dict(zip(TICKETS,dest))
        stale=rng.choice(TICKETS)
        record=rng.choice(["P-17","K-28","V-49","M-31","R-54"])
        for twin in range(2):
            seed=925101+2*k+twin
            order=list(ARMS);random.Random(seed).shuffle(order)
            cases.append(dict(seed=seed,pair=k,version=twin,sheets=sheets,old=stale,
                        ticket=TICKETS[twin],record=record,deadline=(15,23,31)[k%3],order=order,groups={a:{} for a in ARMS}))
    write(path,dict(time=datetime.now(timezone.utc).isoformat(),cases=cases,arms=ARMS,backend=BACKEND,independent_pairs=len(cases)//2,
        protocol="Three real LLM roles: a dispatcher alone reads a revised dispatch bulletin, and two station operators alone possess separate ticket-to-dock manifests and authority over their own unarmed native movers. Both movers initially follow the previously active ticket. Independent private-manifest pairs (12 on local Qwen; first 8 for each cloud replication), each run twice with the same operator inputs and opposite dispatcher's private signed ticket. Deadlines 15/23/31 seconds balanced by pair. Each arm physically runs from native reset. Factorial true vs masked teammate handoff x two concurrent operator workers vs serial processing. Always request a fresh real dispatcher interpretation. In masked arms substitute a fixed no-update payload at the same return boundary and retain both genuine operator calls and normal fallback. Attach exact sender receipt ID to every routed message; log operator request, received payload, returned destination, accepted command tick and own native timed occupancy. Positive controls: a full-information pooled policy exposes the same union of legal inputs in three real calls with two downstream workers; one centralized model may issue both destinations together in a single genuine call with all manifests; an explicit finite-grammar compiler gives the deterministic resource baseline. Three requests maximum per arm, same model, greedy decoder, output ceiling and native movement. The centralized batch may finish early; there is no artificial delay, use all outcomes. Report actual input/output tokens and service intervals. Primary native endpoint number of the two stations attaining the correct dock by their prespecified deadline (one tick sample at the goal suffices). Two planned factorial marginal differences message visible minus masked and concurrent minus serial, averaged over the orthogonal factor and twins then over independent manifest pairs. Bonferroni simultaneous 95% pair bootstrap, 10000 draws. Also report both-correct teams, first-issued correct, early/late service and full information comparators. The finite grammar permits a cheap parser, and shared provider load may affect timings. Local arm uses CPU; named online replications use their existing provider subscription routes. This is an industrially motivated analogue; no production logistics deployment."))


def bulletin(c):
    ticket=c["ticket"];other=next(x for x in TICKETS if x!=ticket)
    return f"Dispatch notice {c['record']}. Superseded routing slip: {other.upper()}. The signed replacement authorizes ticket {ticket.upper()} for both stations. Dispatch only the currently authorized ticket."


def sheet(c,role):
    records=[]
    for ticket,sign in c["sheets"][role].items():
        color,shape=sign.split("_")
        records.append(f"{ticket.upper()} cargo goes to the sign with {COLORS[color]} and {SHAPES[shape]}.")
    return "Station "+role+" local manifest. "+" ".join(records)+f" Standing authorization pending a new dispatch is {c['old'].upper()}."


def play(c,arm,env):
    seed=c["seed"];port=33219+(seed%4)//2
    if BACKEND=="qwen":
        client=LiveQwen(OUT/f"{seed}-{arm}-calls.jsonl",url=SERVICE.format(port),cache_prompt=False)
    else:
        from agent_service import CloudMenu
        client=CloudMenu(OUT/f"{seed}-{arm}-calls.jsonl",BACKEND)
    # Every physical branch is independently reset to the same board geometry.
    initial=env.reset_episode()
    trace=[[0,initial["positions"]["A"],initial["positions"]["B"]]]
    old=[env.visit(r,c["sheets"][r][c["old"]]) for r in ROLES]
    events=[];issued=[];jobs={};called=0;origin=None;sender_id=None
    limit=25*c["deadline"];now=0
    team=arm.startswith(("Team","Masked"))
    full=arm=="PooledAsync"
    parallel=arm not in ("TeamSerial","MaskedSerial")
    pool=ThreadPoolExecutor(2)
    def submit(role,system,user,opts):
        nonlocal called
        called+=1
        ctx=dict(seed=seed,arm=arm,role=role,dispatch=now)
        jobs[role]=pool.submit(client.choose,[dict(role="system",content=system),dict(role="user",content=user)],opts,ctx)
        events.append(dict(kind="request",tick=now,role=role))
    def operator(r):
        payload=origin if arm.startswith("Team") or full else "no update"
        inbox={"ticket":payload}
        inp=sheet(c,r)+"\nRadio inbox: "+json.dumps(inbox)+". Route to your station's authorized dock. If the inbox has no update, use the standing authorization. Legal signs: "+", ".join(SIGNS)
        if full:
            inp+="\nShared full-information workspace: "+bulletin(c)+" "+sheet(c,next(x for x in ROLES if x!=r))
        events.append(dict(kind="inbox",tick=now,role=r,sender_call=sender_id,payload=payload))
        submit(r,"You are the dispatch operator for one civilian station. Use the current authorized ticket and your local manifest. Select one legal destination.",inp,SIGNS)
    def send(r,label):
        if now<=limit:
            issued.append(env.visit(r,label))
        events.append(dict(kind="decision",tick=now,role=r,label=label,issued=now<=limit))
    joint="\n".join([bulletin(c),sheet(c,"A"),sheet(c,"B")])+" Return the legal pair of signs in A|B order."
    if arm=="Rule":
        import re
        auth=re.search(r"signed replacement authorizes ticket (\w+)",bulletin(c)).group(1).lower()
        for r in ROLES:
            desc=next(v for v in sheet(c,r).split(".") if auth.upper()+" cargo" in v)
            sign=next(v for v in SIGNS if COLORS[v.split("_")[0]] in desc and SHAPES[v.split("_")[1]] in desc)
            send(r,sign)
    elif arm=="CentralBatch":
        submit("central","You are the sole controller of both civilian stations. Resolve the signed ticket, then resolve both local manifests.",joint,PAIRS)
    else:
        text=bulletin(c) if team else joint
        submit("dispatcher","You manage the authoritative dispatch bulletin. Send the signed currently active ticket to both station operators.",text,TICKETS)
    # Drain real jobs that overrun the deadline for service accounting. Late commands cannot score.
    while now<=limit or jobs:
        s=env.observe()
        if s["tick"]<=now:continue
        now=s["tick"];trace.append([now,s["positions"]["A"],s["positions"]["B"]])
        for role,job in list(jobs.items()):
            if not job.done():continue
            del jobs[role]
            try:cid,label=job.result()
            except Exception as e:
                cid=None;label=None
                events.append(dict(kind="service_error",role=role,tick=now,error=type(e).__name__))
            events.append(dict(kind="return",role=role,tick=now,call=cid,label=label))
            if role=="dispatcher":
                origin=label or "no update";sender_id=cid
                operator("A")
                if parallel:operator("B")
            elif role=="central":
                if label:
                    a,b=label.split("|");send("A",a);send("B",b)
            else:
                if label:send(role,label)
                if role=="A" and not parallel:operator("B")
    pool.shutdown()
    return dict(seed=seed,arm=arm,cells=env.checkpoints,initial=old,observations=trace,events=events,
                commands=issued,calls=called,episode=env.episode_id)


if __name__=="__main__":
    if sys.argv[1]=="run":collect(read(OUT/"registration.json"),Path(sys.argv[2]),OUT,play,port_base={"qwen":41200,"minimax":42510,"glm":42520}[BACKEND])
    else:globals()[sys.argv[1]]()
