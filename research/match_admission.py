"""Bound new local tournament processes by host capacity during experimental runs."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import msvcrt
import os
import json
from pathlib import Path
import time

class Memory(ctypes.Structure):
    _fields_=[('cb',wintypes.DWORD)]+[(k,ctypes.c_size_t) for k in
        'CommitTotal CommitLimit CommitPeak PhysicalTotal PhysicalAvailable SystemCache KernelTotal KernelPaged KernelNonpaged PageSize'.split()]+[(k,wintypes.DWORD) for k in ('HandleCount','ProcessCount','ThreadCount')]

def commit_available():
    v=Memory();v.cb=ctypes.sizeof(v)
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(v),v.cb):raise ctypes.WinError()
    return (v.CommitLimit-v.CommitTotal)*v.PageSize

@contextmanager
def admit(dest,study):
    # These flags are inherited only by the engine child of this experiment process.
    ctypes.windll.kernel32.SetErrorMode(0x0001|0x0002)
    directory=study/'admissions';directory.mkdir(exist_ok=True)
    marker=directory/(dest.name+'.active');mux=directory/'admission.lock'
    quota=directory/'go-quota.json'
    uses_go=dest.name.split('-',1)[1] not in ('resident','deepseek-flash')
    routes=dest.parent/'route-registration.json'
    if routes.exists() and dest.name in json.loads(routes.read_text(encoding='utf8'))['minimax_direct']:
        uses_go=False
    with mux.open('a+b') as lock:
        if not mux.stat().st_size:lock.write(b'1');lock.flush()
        while True:
            if uses_go and quota.exists() and json.loads(quota.read_text(encoding='utf8'))['resume_epoch']:
                time.sleep(5);continue
            if (study/'admissions-paused').exists():
                time.sleep(5);continue
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                time.sleep(1);continue
            acquired=False;already=False
            try:
                if dest.exists() or marker.exists():already=True
                else:
                    running={p.parent.name for b in ('paired','recovery','service-recovery','endpoint-recovery') for p in (study/b).glob('*/manifest.json') if not (p.parent/'report.json').exists()}
                    running.update(p.stem for p in directory.glob('*.active'))
                    if (len(running)<int(os.environ.get('OPENRA_MATCH_PARALLEL','12'))
                            and commit_available()>float(os.environ.get('OPENRA_MATCH_MIN_FREE_GIB','6'))*2**30):
                        marker.write_text(str(os.getpid()));acquired=True
            finally:
                lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
            if already:
                yield False;return
            if acquired:break
            time.sleep(4)
    try:yield True
    finally:marker.unlink(missing_ok=True)
