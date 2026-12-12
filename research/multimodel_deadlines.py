"""Transfer the frozen last-call dispatch rule across three real task-program compilers."""
import argparse,ast,hashlib,json,os,time,urllib.request
from pathlib import Path
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from multimodel_match import SERVICES
from deadline_study import controller,instance,SERVICE,TRAVEL
from checkpoint_runner import PuzzleEnvironment,Schedule

PROMPT=("Write a one-line Python return statement for a courier policy using the available sign catalog. "
        "The clue specifies a color and a shape. Generate a literal catalog lookup such as "
        "return catalog['SIGN_ID'], replacing SIGN_ID with the correct ID. Return JSON with only the string field source.")
class Compiler:
    def __init__(self,model,path):
        self.model=model;self.path=path
    def complete(self,system,prompt,ctx):
        task=json.loads(prompt);ids=sorted(task['catalog'])
        messages=[dict(role='system',content=PROMPT),dict(role='user',content=task['request']+'\nCatalog: '+', '.join(ids))]
        url,key=SERVICES[self.model];p=dict(model=self.model,messages=messages,max_tokens=512,temperature=0,
            response_format={'type':'json_object'})
        headers={'Authorization':'Bearer '+os.environ[key],'Content-Type':'application/json','User-Agent':'SuperAgent-OpenRA/1.0'}
        if self.model=='deepseek-flash':p['thinking']={'type':'disabled'}
        else:headers['x-opencode-session']=self.path.stem
        rec=dict(context=ctx,model=self.model,request=p,started=time.monotonic())
        try:
            q=urllib.request.Request(url,data=json.dumps(p).encode(),headers=headers)
            with urllib.request.urlopen(q,timeout=55) as f:reply=json.load(f)
            rec['reply']=reply
            choice=reply['choices'][0]
            if choice['finish_reason']!='stop':raise ValueError('incomplete generation')
            content=choice['message']['content'].strip()
            if content.startswith('```') and content.endswith('```'):content=content.split('\n',1)[1][:-3].strip()
            source=json.loads(content)['source'];body=ast.parse(source.strip()).body
            if len(body)!=1 or not isinstance(body[0],ast.Return):raise ValueError('return statement required')
            expr=body[0].value
            if not(isinstance(expr,ast.Subscript) and isinstance(expr.value,ast.Name) and expr.value.id=='catalog'
                   and isinstance(expr.slice,ast.Constant) and expr.slice.value in ids):
                raise ValueError('literal catalog lookup required')
            label=expr.slice.value;rec['compiled_sign']=label
            return dict(call=1,content=json.dumps({'checkpoint':label}),finish_reason='stop')
        except Exception as ex:
            rec['error']=type(ex).__name__+': '+str(ex)[:150]
            return dict(call=1,error=rec['error'])
        finally:
            rec['finished']=time.monotonic()
            self.path.write_text(json.dumps(rec,ensure_ascii=False),encoding='utf8')
def main():
    p=argparse.ArgumentParser();p.add_argument('out',type=Path);out=p.parse_args().out
    out.mkdir(exist_ok=False,parents=True)
    cases=[instance(i,97801+i) for i in range(9)]
    combinations=[(m,a) for m in SERVICES for a in ('EDF','Coverage')]
    orders=[]
    for i in range(len(cases)):
        # Cyclic Latin arrangement; reverse arm order within each family on alternate blocks.
        famrank=sum(c['family']==cases[i]['family'] for c in cases[:i])
        models=list(SERVICES);k=i%3
        models=models[k:]+models[:k]
        orders.append([(m,a) for idx,m in enumerate(models) for a in
            (('EDF','Coverage') if (idx+famrank)%2==0 else ('Coverage','EDF'))])
    (out/'registration.json').write_text(json.dumps(dict(cases=cases,orders=orders,service_s=SERVICE,travel_s=TRAVEL,
        endpoint='at least one native arrival by selected role deadline; score each actual cell from game observations',
        unit='paired seed within family; primary sign test on across-model seed total in six tight seeds; per model descriptive',
        bounds='one call, max 512 generated tokens, same program grammar, temperature 0; no re-estimation of historical scheduling constants',
        compiler='parse a generated return statement; only a literal sign lookup is admissible; failure remains a miss',
        full_match_study='running concurrently on the same host',per_seed_sessions=6),indent=2))
    play=controller();lock=Lock()
    def block(i):
        c=cases[i];seed=c['seed']
        env=PuzzleEnvironment(out/f'engine-{seed}',35200+i,seed=seed,startup_timeout=55)
        with lock:env.start()
        try:
            for model,arm in orders[i]:
                key=f'{seed}-{model}-{arm}'
                with ThreadPoolExecutor(1) as pool:
                    play(c,arm,Compiler(model,out/(key+'-call.json')),pool,out/key,env,i,Schedule(call_cap=1,quiet=0))
        finally:env.close()
    with ThreadPoolExecutor(3) as ex:list(ex.map(block,range(len(cases))))
if __name__=='__main__':main()

