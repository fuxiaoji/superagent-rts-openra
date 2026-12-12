"""Verify the selected OpenRA runtime against the research lock before launch."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_runtime(engine_dir, engine_bin=None, lock_path=ROOT / 'configs/red_alert/engine.g0.lock.json'):
    engine = Path(engine_dir).resolve()
    lock = json.loads(Path(lock_path).read_text(encoding='utf-8'))
    selected = Path(engine_bin).resolve() if engine_bin is not None else ((ROOT / lock['runtime_bin']).resolve() if lock.get('runtime_bin') else engine / 'bin')
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=engine, capture_output=True, text=True, check=True).stdout.strip()
    if head != lock['engine']['commit']:
        raise ValueError(f'engine commit mismatch: {head}')
    assemblies = lock['runtime_assemblies']
    if len(assemblies) != 5 or len({Path(x['file'].replace('\\', '/')).name for x in assemblies}) != 5:
        raise ValueError('lock must list five distinct runtime assemblies')
    checks = []
    for entry in assemblies:
        path = selected / Path(entry['file'].replace('\\', '/')).name
        actual = _sha(path)
        if actual.lower() != entry['sha256'].lower():
            raise ValueError(f'runtime assembly hash mismatch: {path}')
        checks.append(dict(path=str(path), sha256=actual))
    for entry in lock['engine']['patch']['files']:
        path = engine / entry['file']
        actual = _sha(path)
        if actual.lower() != entry['sha256'].lower():
            raise ValueError(f'patched source hash mismatch: {path}')
        checks.append(dict(path=str(path), sha256=actual))
    return selected, dict(passed=True, engine_commit=head, lock_path=str(Path(lock_path).resolve()),
                          lock_sha256=_sha(Path(lock_path)), checked_files=checks)
