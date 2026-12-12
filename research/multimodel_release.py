"""Export the scored multi-model experiment with prompts, final responses and native evidence."""
import gzip,hashlib,json,sys
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
from score_multimodel import stream,read,MODELS
ROOT=Path(__file__).resolve().parents[1]
def final_only(record):
    reply=record.get('reply',{})
    for choice in reply.get('choices',[]):
        message=choice.get('message',{})
        for k in ('reasoning','reasoning_content','reasoning_details','thinking_blocks'):
            message.pop(k,None)
    return record
def make(dest):
    base=ROOT/'multi-model';manifest=[]
    with ZipFile(dest,'w',ZIP_DEFLATED,compresslevel=5) as z:
        def put(name,data):
            z.writestr(str(name),data);manifest.append((str(name),hashlib.sha256(data).hexdigest()))
        def add(p,name=None):put(name or p.relative_to(ROOT).as_posix(),p.read_bytes())
        def encoded(x):return json.dumps(x,ensure_ascii=False,separators=(',',':')).encode('utf8')
        def gz(rows):return gzip.compress(b''.join(encoded(x)+b'\n' for x in rows),mtime=0)
        def export_events(case):
            retain={'model_result','model_request','monitor_event','python_program_wake','python_program_installed','python_task_activated','python_task_deactivated'}
            for e in stream(case,'events.jsonl'):
                if e['kind'] in retain:yield e
                elif e['kind']=='control_state':
                    yield {k:e[k] for k in ('kind','tick','buildings','military_outcome')}
        add(base/'README.md','README.md')
        for p in sorted((ROOT/'research').glob('*.py')):
            if p.name.startswith(('multimodel','wake_full')) or p.name in ('score_multimodel.py','deadline_study.py','checkpoint_runner.py',
                    'native_pilot.py','live_qwen.py'):add(p)
        for p in sorted((ROOT/'paper').iterdir()):
            if p.name=='main.pdf' or p.suffix in ('.tex','.bib','.sty','.bst') or p.name in ('last-call.pdf','wake-in-play.pdf',
                    'fullgame-wakes.pdf','workers-in-play.pdf','crossfire-economy.pdf','live-evidence.pdf','multimodel-fullgames.pdf','execution-supplement.pdf','multimodel-trajectories.pdf','wake-full-24.pdf','wake-full-case.pdf'):
                if p.name!='supplement.tex':add(p)
        for p in sorted(base.glob('*-probe.json')):add(p)
        for p in sorted(base.glob('*.csv')):add(p)
        for p in sorted(base.glob('deadline-results.json')):add(p)
        for p in sorted((base/'high-budget').glob('*.csv')):add(p)
        wake=base/'wake-full'
        for p in sorted(wake.glob('*.csv')):add(p)
        add(wake/'results.json')
        for sub in ('paired','high-budget/paired','wake-full'):
            study=base/sub;reg=read(study/'registration.json');add(study/'registration.json')
            schedule=reg['games'] if sub=='wake-full' else [(seed,m) for seed in reg['seeds'] for m in reg['arms']]
            for seed,m in schedule:
                case=study/f'{seed}-{m}';prefix=case.relative_to(ROOT).as_posix()
                rep=read(case/'report.json')
                keys=('status','error','seed','wake','request_budget','terminal','clock','last_observed_tick','last_observed_wall_s','study_model',
                      'military_outcome','provider_usage','engine_exit_code','research_match_completed','results')
                put(prefix+'/report.json',encoded({k:rep[k] for k in keys if k in rep}))
                put(prefix+'/events.jsonl.gz',gz(export_events(case)))
                if (case/'model-calls.jsonl').exists():
                    put(prefix+'/model-calls.jsonl.gz',gz(final_only(x) for x in stream(case,'model-calls.jsonl')))
                for log in case.rglob('debug.log'):
                    lines=[l for l in log.read_text(encoding='utf8',errors='replace').splitlines()
                           if 'RESEARCH_WORLD' in l and 'game_over=True' in l]
                    if lines:put(prefix+'/native/debug.log',('\n'.join(lines)+'\n').encode())
                for p in case.rglob('*.orarep'):add(p,prefix+'/native/'+p.name)
        study=base/'fixed-input'
        for p in sorted(study.iterdir()):
            if p.suffix=='.csv' or p.name=='registration.json' or p.name.endswith('-messages.json'):
                add(p)
            elif p.suffix=='.json':put(p.relative_to(ROOT).as_posix(),encoded(final_only(read(p))))
        study=base/'deadlines';add(study/'registration.json')
        for p in sorted(study.glob('*/result.json')):add(p)
        for p in sorted(study.glob('*-call.json')):put(p.relative_to(ROOT).as_posix(),encoded(final_only(read(p))))
        original=ROOT.parent/'SuperAgent-OpenRA-Live-Research.zip'
        existing={n for n,_ in manifest}
        with ZipFile(original) as older:
            for name in older.namelist():
                if name=='README.md':
                    put('REPRODUCE-previous.md',older.read(name))
                elif name not in existing and name!='SHA256SUMS.txt':
                    put(name,older.read(name))
        z.writestr('SHA256SUMS.txt',''.join(h+'  '+n+'\n' for n,h in manifest))
    print(len(manifest),'files',dest.stat().st_size,'bytes')
if __name__=='__main__':make(Path(sys.argv[1]))


