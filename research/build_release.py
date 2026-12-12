"""Build the paper and research bundle from an explicit list of public experiment outputs."""
import argparse, ast, hashlib, json, os
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
from analyze_live import ROOT

def native_files(repo):
    pending=['scripts/red_alert/run_research_game.py','research/embodied_openra/tasks.py',
        'research/embodied_openra/adapter.py','research/online_reports/client.py']
    snap=next((ROOT/'live-llm'/'crossfire').glob('*/source_snapshot'),None)
    if snap: pending += [p.relative_to(snap).as_posix() for p in snap.rglob('*.py')]
    found=set()
    while pending:
        rel=pending.pop()
        src=repo/rel
        if rel in found or not src.is_file():continue
        found.add(rel)
        relative=Path(rel).parent.parts
        for n in ast.walk(ast.parse(src.read_text(encoding='utf-8-sig'))):
            modules=[]
            if isinstance(n,ast.Import):modules=[a.name.split('.') for a in n.names]
            if isinstance(n,ast.ImportFrom):
                stem=list(relative[:len(relative)-n.level+1]) if n.level else []
                if n.module:stem+=n.module.split('.')
                modules=[stem]+[stem+a.name.split('.') for a in n.names]
            for mod in modules:
                if mod and mod[0] in ('scripts','adapters','research'):
                    name='/'.join(mod)
                    for candidate in (name+'.py',name+'/__init__.py'):
                        if candidate not in found and (repo/candidate).is_file():pending.append(candidate)
        for parent in src.relative_to(repo).parents:
            init=(parent/'__init__.py').as_posix()
            if init not in found and (repo/init).is_file():pending.append(init)
    yield from sorted(found)
def build(repo,out):
    files=[]
    with ZipFile(out,'w',compression=ZIP_DEFLATED,compresslevel=5,allowZip64=True) as z:
        def put(name,data):
            z.writestr(name,data);files.append((name,len(data),hashlib.sha256(data).hexdigest()))
        def add(file,name=None):
            put(name or file.relative_to(ROOT).as_posix(),file.read_bytes())
        add(ROOT/'README.md','README.md')
        for p in sorted((ROOT/'paper').iterdir()):
            if p.suffix in ('.pdf','.tex','.bst','.sty','.bib') and p.name not in ('supplement.tex','support-v28.pdf','handoff-v28-detailed.pdf'):add(p)
        for p in sorted((ROOT/'data').iterdir()):
            if p.is_file():add(p)
        for p in sorted((ROOT/'research').glob('*.py')):add(p)
        for name in ('native-pilot','wake-transfer-r2'):
            b=ROOT/name;add(b/'registration.json')
            for p in sorted(b.glob('*/result.json')):add(p)
        for name in ('confirmation','isolated','deadlines','occupancy','crossfire','wake-openings'):
            base=ROOT/'live-llm'/name
            for p in sorted(base.glob('*registration.json')):add(p)
            for glob in ('*-calls.jsonl','*/result.json','*/economic-*.jsonl','*/wake-*.jsonl'):
                for p in sorted(base.glob(glob)):add(p)
            for d in sorted(base.glob('*/report.json')):
                r=json.loads(d.read_text())
                keep=('status','last_observed_tick','error','terminal','online_economy','seed','map','opponent','clock',
                      'military_outcome','research_match_completed','command_batches','commands_submitted','engine_exit_code')
                put(d.relative_to(ROOT).as_posix(),json.dumps({k:r[k] for k in keep if k in r},indent=2).encode())
                for debug in d.parent.rglob('debug.log'):
                    rows=[x for x in debug.read_text(encoding='utf8',errors='replace').splitlines()
                          if 'RESEARCH_WORLD' in x and 'game_over=True' in x]
                    if rows:put(d.parent.relative_to(ROOT).as_posix()+'/native/debug.log',('\n'.join(rows)+'\n').encode())
                if name=='crossfire':
                    for p in d.parent.rglob('*.orarep'):add(p,d.parent.relative_to(ROOT).as_posix()+'/native/'+p.name)
                    if (d.parent/'legal-observations.jsonl.gz').is_file():add(d.parent/'legal-observations.jsonl.gz')
        for rel in native_files(repo):add(repo/rel,'native-project/'+rel)
        conf=repo/'configs/red_alert'
        for name in ['engine.g0.lock.json','engine.repair-v7.lock.json','patches/g0-stable-runtime.patch','patches/g0-repair-v7.patch']:
            add(conf/name,'native-project/configs/red_alert/'+name)
        runtime='artifacts/red_alert/g0/20261111-native'
        for variant in ['bin-v6','bin-v7']:
            for p in sorted((repo/runtime/variant).rglob('*')):
                if p.is_file():add(p,'native-project/'+p.relative_to(repo).as_posix())
        for name in ['source/LICENSE','source/OpenRA/COPYING','source/OpenRA/AUTHORS']:
            p=repo/runtime/name;add(p,'native-project/'+p.relative_to(repo).as_posix())
        for p in sorted((repo/runtime/'source/openra_env/generated').glob('*.py')):
            add(p,'native-project/'+p.relative_to(repo).as_posix())
        z.writestr('SHA256SUMS.txt',''.join(digest+'  '+name+'\n' for name,_,digest in files))
    print(len(files),'files',out.stat().st_size,'bytes')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('native_project',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args();build(a.native_project,a.out)


