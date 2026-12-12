"""Verify release checksums and rescore the extracted multi-model evidence."""
from pathlib import Path
import csv
import hashlib
import os
import subprocess
import sys
import zipfile
from tempfile import TemporaryDirectory

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def verify(archive):
    with TemporaryDirectory() as td, zipfile.ZipFile(archive) as z:
        dest=Path(td)
        listed=z.read('SHA256SUMS.txt').decode().splitlines()
        assert len(listed)==len(z.namelist())-1==len(set(z.namelist()))-1
        secrets=[os.environ[k].encode() for k in ('DEEPSEEK_API_KEY','OPENCODE_GO_API_KEY') if os.environ.get(k)]
        for row in listed:
            checksum,name=row.split('  ',1)
            data=z.read(name)
            assert hashlib.sha256(data).hexdigest()==checksum,name
            assert not any(k in data for k in secrets),name
        z.extractall(dest)
        study=dest/'multi-model'
        paths=list(study.glob('*.csv'))+list((study/'high-budget').glob('*.csv'))+[study/'deadline-results.json',study/'fixed-input/results.csv']
        wake=study/'wake-full'
        if wake.exists():paths+=list(wake.glob('*.csv'))+[wake/'results.json']
        expected={p:digest(p) for p in paths}
        for args in [
            ['research/score_multimodel.py','multi-model','both'],
            ['research/score_multimodel.py','multi-model/high-budget','whole'],
            ['research/multimodel_output.py','multi-model/fixed-input','score'],
            ['research/multimodel_trajectory.py']]+([['research/wake_full_score.py']] if wake.exists() else []):
            subprocess.run([sys.executable,'-B',*args],check=True,cwd=dest,stdout=subprocess.DEVNULL)
        assert all(digest(p)==v for p,v in expected.items())
        ids=[]
        for p,key in [(study/'full-calls.csv','id'),(study/'high-budget/full-calls.csv','id'),
                      (study/'deadline-runs.csv','reply_id'),(study/'fixed-input/results.csv','id')]+([(wake/'calls.csv','id')] if wake.exists() else []):
            with p.open(encoding='utf8') as f:ids.extend(r[key] for r in csv.DictReader(f) if r[key])
        assert len(ids)==len(set(ids))
        print(f'{len(listed)} file checksums, {len(paths)} independently regenerated result files, {len(ids)} distinct API completion IDs.')
if __name__=='__main__':verify(Path(sys.argv[1]))

