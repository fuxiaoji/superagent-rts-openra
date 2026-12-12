"""Run the existing V9 native RA controller with a named chat-completion service."""
import json,os,sys,threading,time,urllib.request,urllib.error
from pathlib import Path

SERVICES={
    "deepseek-flash":("https://api.deepseek.com/chat/completions","DEEPSEEK_API_KEY"),
    "glm-5.3-flash":("https://opencode.ai/inference/go/openai/v1/chat/completions","OPENCODE_GO_API_KEY"),
    "minimax-m3.1-flash":("https://opencode.ai/inference/go/openai/v1/chat/completions","OPENCODE_GO_API_KEY")}
LIMIT=2048
class MatchProvider:
    def __init__(self,config,ledger):
        self.model=os.environ['RA_STUDY_MODEL']
        self.url,key=SERVICES[self.model]
        self.path=Path(ledger).with_name('model-calls.jsonl')
        self.wire_model=self.model
        self.direct_minimax=False
        assignment=self.path.parent.parent/'route-registration.json'
        if self.model=='minimax-m3.1-flash' and assignment.exists():
            routes=json.loads(assignment.read_text(encoding='utf8'))
            self.direct_minimax=self.path.parent.name in routes['minimax_direct']
        if self.direct_minimax:
            self.url,key='https://api.minimax.cn/v1/chat/completions','MINIMAX_CODING_API_KEY'
            self.wire_model='MiniMax-M3.1-Flash'
            self.path.with_name('provider-route.json').write_text(json.dumps(dict(route='minimax-official',endpoint=self.url,model=self.wire_model)),encoding='utf8')
        self.key=os.environ[key]
        self.lock=threading.Lock();self.count=0;self.reserved=0.;self.spent=0.;self.disabled=False
    def __call__(self,msgs):
        identity=json.loads(msgs[-1]['content'])
        role=identity['role']
        payload=dict(model=self.wire_model,messages=msgs,max_tokens=LIMIT,temperature=0,response_format={'type':'json_object'})
        headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json','User-Agent':'SuperAgent-OpenRA/1.0'}
        ds=self.model=='deepseek-flash'
        if ds:payload['thinking']={'type':'disabled'}
        else:headers['x-opencode-session']='ra-v9-'+self.path.parent.name+'-'+role
        if self.direct_minimax:headers.pop('x-opencode-session',None)
        body=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
        reserve=((len(body)+128)*3+LIMIT*12)/1e6 if ds else 0.
        with self.lock:
            if self.disabled:raise RuntimeError('service stopped')
            if ds and self.spent+self.reserved+reserve>float(os.environ.get('RA_DS_CAP_CNY', '3.8')):
                self.disabled=True
                raise RuntimeError('study spend ceiling')
            self.count+=1;n=self.count;self.reserved+=reserve
        rec=dict(call=n,request_id=identity['request_id'],role=role,requested_model=self.model,
            observation_tick=identity['observation_tick'],request=payload,started=time.monotonic())
        if self.direct_minimax:rec['provider_route']='minimax-official'
        charge=reserve
        try:
            req=urllib.request.Request(self.url,data=body,headers=headers)
            with urllib.request.urlopen(req,timeout=70) as resp:reply=json.load(resp)
            service_code=(reply.get('base_resp') or {}).get('status_code',0)
            if self.direct_minimax and service_code:
                rec['service_error_code']=service_code
                raise RuntimeError(f'MiniMax service error {service_code}')
            rec['reply']=reply
            usage=reply.get('usage',{})
            if ds and 'prompt_tokens' in usage and 'completion_tokens' in usage:
                if 'RA_DS_CAP_CNY' in os.environ:
                    charge=(2*usage['prompt_tokens']+8*usage['completion_tokens'])/1e6
                else:
                    charge=(3*usage['prompt_tokens']+12*usage['completion_tokens'])/1e6
            choice=reply['choices'][0]
            if choice['finish_reason']!='stop':raise ValueError('incomplete generation')
            s=choice['message']['content'].strip()
            if s.startswith('```') and s.endswith('```'):s=s.split('\n',1)[1][:-3].strip()
            plan=json.loads(s)
            if not isinstance(plan,dict):raise ValueError('expected a JSON object')
            return plan
        except urllib.error.HTTPError as e:
            rec['error']='HTTP '+str(e.code)
            if e.code in (401,402,403):self.disabled=True
            raise RuntimeError(rec['error']) from None
        except Exception as e:
            rec['error']=type(e).__name__+': '+str(e)[:180]
            raise
        finally:
            rec['finished']=time.monotonic();rec['conservative_cost_cny']=round(charge,6) if ds else None
            with self.lock:
                self.spent+=charge;self.reserved-=reserve
                with self.path.open('a',encoding='utf8') as f:f.write(json.dumps(rec,ensure_ascii=False)+'\n')
    def usage_snapshot(self):
        with self.lock:return dict(model=self.model,calls=self.count,disabled=self.disabled,conservative_cost_cny=self.spent)
    def close(self):pass

def main():
    root=Path(os.environ['OPENRA_RESEARCH_ROOT']).resolve()
    path=root/'scripts/red_alert/run_research_game.py'
    base=Path(__file__).resolve().parents[1]/'multi-model'
    src=path.read_text(encoding='utf8')
    edits={
        "ROOT = Path(__file__).resolve().parents[2]":"ROOT = base_root",
        "allowed = (ROOT / 'artifacts/red_alert').resolve()":"allowed = study_dir",
        "from research.red_alert.deepseek_provider import DeepSeekProvider":"DeepSeekProvider = MatchProvider",
        "    handles = []":"    report['study_model'] = os.environ['RA_STUDY_MODEL']\n    handles = []",
        "if pool and pool.submit(":"if pool and not provider.disabled and pool.submit(",
        "if usage.get('access_failure_http_status') or any(r.get('http_status')==400 for r in usage.get('records',[])) or errors_in_row >= 6:":"if errors_in_row >= 6:",
        "raise RuntimeError('provider service unavailable; stopping dispatch and preserving run')":"provider.disabled = True",
    }
    for old,new in edits.items():
        if src.count(old)!=1:raise ValueError(old)
        src=src.replace(old,new)
    if os.environ.get('RA_FILM_LIVE') == '1':
        src=src.replace("str(engine_bin / 'OpenRA.dll')", "str(Path(os.environ['RA_FILM_BIN']) / 'OpenRA.dll')")
        src=src.replace("'Game.Platform=Null'", "'Game.Platform=Default', 'Graphics.Mode=Windowed', 'Graphics.WindowedSize=640,360', 'Graphics.CapFramerate=True', 'Graphics.MaxFramerate=24', 'Graphics.VSync=False', 'Sound.MusicVolume=0', 'Sound.SoundVolume=0'")
        src=src.replace("        support.mkdir()", "        support.mkdir()\n        shutil.copytree(Path(os.environ['RA_FILM_CONTENT']), support / 'Content')")
    ns=dict(__file__=str(path),__name__='native_match',base_root=root,study_dir=base,MatchProvider=MatchProvider)
    exec(compile(src,str(path),'exec'),ns)
    return ns['main']()
if __name__=='__main__':sys.exit(main())

