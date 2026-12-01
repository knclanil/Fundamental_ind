import json
from types import SimpleNamespace
from run_all import run, PHASES
class DB:
    def occupied(self): return 100
    def storage(self): return 200

def test_all(tmp_path):
    calls=[]
    def execute(args, **kw):
        calls.append(args[1:]); return SimpleNamespace(returncode=0)
    assert run(db=DB(), execute=execute, root=tmp_path)==0
    assert [x[0] for x in calls]==[x[0] for x in PHASES.values()]
    assert calls[0][calls[0].index('--limit')+1]=='-1'

def test_stop(tmp_path):
    calls=[]
    def execute(args, **kw):
        calls.append(args); return SimpleNamespace(returncode=1)
    assert run(db=DB(),execute=execute,root=tmp_path)==1
    assert len(calls)==1

def test_guard(tmp_path):
    db=DB(); db.storage=lambda:400_000_000
    assert run(db=db,execute=lambda *a,**k:None,root=tmp_path)==0
    assert json.loads((tmp_path/'full_sweep.json').read_text())['outcome']=='STORAGE_GUARD'
