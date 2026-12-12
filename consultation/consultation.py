"""Paired, single-worker consultation benchmark with a hidden task-arrival event."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
import json
from math import ceil
from pathlib import Path
import random
import statistics
import sys
import time

OUT = Path(__file__).resolve().parent
SOURCE = OUT / "inputs"
HORIZON = 9
METHODS = ("fifo","edf","lst","total","greedy","reserve","rollout","evc","no-signal","no-memo","oracle")


@dataclass(frozen=True)
class Task:
    role: int
    key: int
    release: int
    cutoff: int
    deadline: int
    resident: float


@dataclass(frozen=True)
class Scene:
    first: tuple
    later: tuple
    replaced: frozenset
    reveal: int
    signal: int
    rates: tuple
    arrived: bool


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(json.dumps(value, indent=2)+"\n", encoding="utf8")


def reply_bank():
    registration = read(SOURCE/"factor-confirmation/answer-bank/registration.json")
    banks = ([], [])
    for index, case in enumerate(registration["cases"]):
        for model, role in product(("glm-5.3-flash","minimax-m3.1-flash"),"AB"):
            rec = read(SOURCE/f"factor-confirmation/answer-bank/{case['seed']}-{model}-{role}.json")
            target = next(c["expected"] for c in case["checkpoints"] if c["role"] == role)
            banks[int(index>=len(registration["cases"])//2)].append((max(1,ceil((rec["finished"]-rec["started"])/4)),
                         rec.get("compiled_sign")==target))
    return banks


def episode(seed, regime):
    rng=random.Random(seed)
    roles=rng.randint(2,5)
    reveal=rng.randint(2,3)
    signal=rng.randrange(2)
    overlap=rng.choice((.0,.25,.5,.75,1.0))
    first=[]
    for role in range(roles):
        key=rng.choice(first).key if first and rng.random()<overlap else role
        cutoff=rng.randint(1,6)
        first.append(Task(role,key,0,cutoff,cutoff+rng.randint(1,3),rng.choice((.0,.2,.5,.8,.95))))
    affected=rng.sample(range(roles),rng.randint(1,roles))
    later=[]
    for role in affected:
        key=rng.choice(first).key if rng.random()<overlap else roles+role
        cutoff=min(HORIZON-1,reveal+rng.randint(1,5))
        later.append(Task(role,key,reveal,cutoff,cutoff+rng.randint(1,3),rng.choice((.0,.2,.5,.8))))
    rates=(.18,.82)
    true_rates={"informative":rates, "weak_signal":(.42,.58),
                "shuffled":(.5,.5), "reversed":(.82,.18), "static":(.0,.0)}[regime]
    return Scene(tuple(first),tuple(later),frozenset(affected),reveal,signal,rates,
                 rng.random()<true_rates[signal])


class Problem:
    def __init__(self, scene, distribution, *, memo=True, clairvoyant=None, actual=None, ignore_signal=False):
        self.scene=scene
        self.tasks=scene.first+scene.later
        self.dist=distribution
        self.memo=memo
        self.clairvoyant=clairvoyant
        self.actual=actual
        self.rate=.5 if ignore_signal else scene.rates[scene.signal]

    def active(self, world):
        if world==1:
            return tuple(i for i,x in enumerate(self.tasks)
                         if i>=len(self.scene.first) or x.role not in self.scene.replaced)
        return tuple(range(len(self.scene.first)))

    def absorb(self,t,cache,won,world,reply=-1):
        for i in self.active(world):
            item=self.tasks[i]
            if item.release<=t<=item.cutoff and ((cache>>item.key)&1 or item.key==reply):
                won |= 1<<i
        return won

    def actions(self,s):
        t,b,cache,won,world,tried=s
        phase=10*int(t>=self.scene.reveal)
        keys={
            self.tasks[i].key for i in self.active(world)
            if self.tasks[i].release<=t<self.tasks[i].cutoff and not ((won>>i)&1)
            and not ((tried>>(phase+self.tasks[i].key))&1)
        }
        return (*sorted(keys),-1) if b and keys else (-1,)

    def transitions(self,s,key):
        t,b,cache,won,world,tried=s
        outcomes=(((1,True),1.),) if key<0 else self.dist
        if key>=0 and self.actual is not None:
            outcomes=((self.actual[int(t>=self.scene.reveal),key],1.),)
        for (duration,correct),mass in outcomes:
            end=min(HORIZON,t+duration)
            branching=world==-1 and end>=self.scene.reveal
            if not branching:
                possible=((world,1.),)
            elif self.clairvoyant is not None:
                possible=((self.clairvoyant,1.),)
            else:
                rate=self.rate
                possible=((0,1-rate),(1,rate))
            for next_world,probability in possible:
                mask=won
                if branching:
                    mask=self.absorb(self.scene.reveal-1,cache,mask,world)
                    mask=self.absorb(self.scene.reveal,cache,mask,next_world)
                mask=self.absorb(end,cache,mask,next_world,key if correct else -1)
                next_cache=cache
                if self.memo and key>=0 and correct:
                    next_cache|=1<<key
                attempted=tried
                if key>=0:
                    attempted|=1<<(key+10*int(t>=self.scene.reveal))
                yield mass*probability,(end,b-(key>=0),next_cache,mask,next_world,attempted)

    def reward(self,s,weight=True):
        _,_,_,won,world,_=s
        return sum((1-self.tasks[i].resident if weight else 1.)
                   for i in self.active(world) if (won>>i)&1)

    def greedy(self,s,kind):
        keys=self.actions(s)[:-1]
        if not keys:
            return -1
        t=s[0]
        if kind in ("fifo","edf","lst"):
            def priority(k):
                items=[self.tasks[i] for i in self.active(s[-2]) if self.tasks[i].key==k
                       and self.tasks[i].release<=t<self.tasks[i].cutoff]
                if kind=="fifo":
                    return min(x.release for x in items),k
                if kind=="edf":
                    return min(x.deadline for x in items),k
                service=sum(d*p for (d,_),p in self.dist)
                return min(x.cutoff-t-service for x in items),k
            return min(keys,key=priority)
        weighted=kind!="total"
        wait=sum(p*self.reward(after,weighted) for p,after in self.transitions(s,-1))
        def gain(k):
            return sum(p*self.reward(after,weighted) for p,after in self.transitions(s,k))-wait
        pick=max(keys,key=lambda k:(round(gain(k),11),-k))
        return pick if gain(pick)>1e-10 else -1

    def reserve(self,s):
        before=self.reward(s)
        gain=lambda k,state: sum(p*self.reward(a) for p,a in self.transitions(state,k))-self.reward(state)
        wait_states=list(self.transitions(s,-1))
        best_key,best_score=-1,0.
        forecast=self.rate if s[-2]==-1 else 0.
        # Value one reserved consultation with the same public arrival and service model.
        future=self.scene.reveal
        future_state=(future,1,s[2],s[3],1,s[5])
        reserve_value=forecast*max((gain(k,future_state) for k in self.actions(future_state)[:-1]), default=0.)
        for k in self.actions(s)[:-1]:
            immediate=gain(k,s)
            delayed=sum(p*max(0.,gain(k,a)) for p,a in wait_states if k in self.actions(a))
            score=immediate+max(0.,immediate-delayed)-(reserve_value if s[1]==1 else 0.)
            if score>best_score+1e-10:
                best_key,best_score=k,score
        return best_key

    def solve(self,mode, *, cpu_cap=None):
        deadline = None
        @lru_cache(None)
        def value(s):
            if deadline is not None and time.perf_counter() > deadline:
                raise TimeoutError
            if s[0]>=HORIZON:
                return self.reward(s)
            if mode=="follow":
                return sum(p*value(a) for p,a in self.transitions(s,self.greedy(s,"greedy")) if p)
            return max(sum(p*value(a) for p,a in self.transitions(s,k) if p)
                       for k in self.actions(s))
        def choose(s):
            nonlocal deadline
            deadline = None if cpu_cap is None else time.perf_counter() + cpu_cap
            return max(self.actions(s),key=lambda k:(
                round(sum(p*value(a) for p,a in self.transitions(s,k) if p),10), k<0, -k))
        return choose


def score_case(seed,regime,budget,bank,distribution):
    scene=episode(seed,regime)
    truth=int(scene.arrived)
    rng=random.Random(seed^62001)
    actual={(t,k):rng.choice(bank) for t,k in product(range(2),range(10))}
    resident=[random.Random(seed+86153+191*i).random()<task.resident
              for i,task in enumerate(scene.first+scene.later)]
    rows={}
    paths={}
    for arm in METHODS:
        oracle=arm=="oracle"
        memo=arm!="no-memo"
        model=Problem(scene,distribution,memo=memo,clairvoyant=truth if oracle else None,
                      actual=actual if oracle else None,ignore_signal=arm=="no-signal")
        real=Problem(scene,distribution,memo=memo,clairvoyant=truth,actual=actual)
        initial=(0,budget,0,0,-1,0)
        if oracle:
            # Offline bound optimizes the realized binary endpoint, not its mean.
            real.reward=lambda s,weight=True: sum(not resident[i] for i in real.active(s[-2]) if (s[3]>>i)&1)
            pick=real.solve("evc")
        elif arm in ("evc","no-memo","no-signal","rollout"):
            pick=model.solve("follow" if arm=="rollout" else "evc")
        elif arm=="reserve":
            pick=model.reserve
        else:
            pick=lambda s: model.greedy(s,arm)
        state=initial
        path=[]
        bad=stale=0
        while state[0]<HORIZON:
            key=pick(state)
            _,after=next(real.transitions(state,key))
            if key>=0:
                dur,valid=actual[int(state[0]>=scene.reveal),key]
                bad+=not valid
                stale+=valid and (after[3]==state[3])
                path.append((state[0],key,dur,valid,after[3]^state[3]))
            state=after
        active=real.active(state[-2])
        standing=sum(resident[i] for i in active)
        value=sum(resident[i] or (state[3]>>i)&1 for i in active)
        rows[arm]=(value,budget-state[1],standing,bad,stale,len(active))
        paths[arm]=path
    assert rows["oracle"][0]>=max(v[0] for v in rows.values())
    return rows,paths


def ci(xs, seed):
    rng=random.Random(seed)
    replicas=sorted(statistics.mean(rng.choices(xs,k=len(xs))) for _ in range(1500))
    return [replicas[37],replicas[1461]]


def campaign(quick):
    fit, test=reply_bank()
    dist=tuple((x,n/len(fit)) for x,n in sorted(Counter(fit).items()))
    blocks=((60100,12),) if quick else ((60600,192),)
    regimes=("informative",) if quick else ("informative","weak_signal","shuffled","reversed","static")
    design={"training_receipts":len(fit),"heldout_receipts":len(test),
            "estimated_delay_bins_4s":[(d,ok,p) for (d,ok),p in dist],
            "setting":"single worker, 2-5 roles, 1-4 calls, one stochastic revision event",
            "test_seed_start":blocks[0][0],"scenes_per_cell":blocks[0][1],"regimes":regimes,
            "primary":"evc minus greedy, budget reservation and one-deviation rollout, budgets 2-3, informative signals",
            "version":"A revised role replaces its initial goal. Completed compatible answers can serve new roles before latest-order cutoffs.",
            "score":"A simulated endpoint, not OpenRA. Native movement verification is separate.",
            "minimal_effect":0.05, "seeding":"Test cases frozen at 60600..60791; fit/test replies split by archived case",
            "same_information":"No deployable policy can inspect the realized arrivals, held-out replies, or continuation indicator. One-deviation rollout uses the same event and delay model as EVC."}
    dest=OUT/("smoke" if quick else "simulation")
    dest.mkdir(exist_ok=True)
    write(dest/"design.json",design)
    summary={}
    for regime,budget in product(regimes,range(1,5)):
        results=[]
        for start,n in blocks:
            for seed in range(start,start+n):
                rows,paths=score_case(seed,regime,budget,test,dist)
                results.append({"seed":seed,"values":rows,"dispatches":paths})
        write(dest/f"{regime}-{budget}.json",results)
        methods={m:{"completed":sum(r["values"][m][0] for r in results),
                    "calls":sum(r["values"][m][1] for r in results),
                    "failed_replies":sum(r["values"][m][3] for r in results),
                    "returns_without_immediate_gain":sum(r["values"][m][4] for r in results)}
                 for m in METHODS}
        differences={}
        for rival in ("greedy","reserve","rollout","no-signal","no-memo"):
            delta=[r["values"]["evc"][0]-r["values"][rival][0] for r in results]
            differences[rival]={"mean":statistics.mean(delta),"ci95":ci(delta,306+budget),
                                "better":sum(x>0 for x in delta),"worse":sum(x<0 for x in delta)}
        summary[f"{regime}-{budget}"]={"n":len(results),"targets":sum(r["values"]["evc"][-1] for r in results),"methods":methods,"differences":differences}
        print(regime,budget,{m:x["completed"] for m,x in methods.items()},flush=True)
    write(dest/"summary.json",summary)


if __name__=="__main__":
    campaign("--smoke" in sys.argv)
