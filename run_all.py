"""Sequential full-universe sweep; existing durable queues control retries."""
import json
import os
import subprocess
import sys
from pathlib import Path
from database import DB

PHASES = {
    'CORE': ['fleet.py', '--group', 'CORE', '--limit', '-1', '--minutes', '45'],
    'EXTENDED': ['fleet.py', '--group', 'EXTENDED', '--limit', '-1', '--minutes', '90'],
    'MEMBERSHIP': ['membership.py'],
    'MARKET': ['market.py', '--limit', '2147483647', '--minutes', '75'],
    'ASSETS': ['assets.py', '--limit', '2147483647', '--minutes', '45'],
    'INTELLIGENCE': ['intelligence.py'],
}
REPORTS = {'CORE':'fleet', 'EXTENDED':'fleet', 'MARKET':'market', 'ASSETS':'assets', 'MEMBERSHIP':'membership'}
STOP = {'STORAGE_GUARD', 'STORAGE_GUARD_TRIGGERED', 'DATABASE_FAILURE_STOP', 'ACQUISITION_FAILED'}

def run(group='ALL', market_mode='NORMAL', db=None, execute=subprocess.run, root=Path('reports')):
    if group not in (*PHASES, 'ALL'):
        raise ValueError('Invalid phase')
    if db is None:
        if not os.getenv('TURSO_DATABASE_URL') or not os.getenv('TURSO_AUTH_TOKEN'):
            raise RuntimeError('Remote credentials required')
        db = DB()
    root.mkdir(parents=True, exist_ok=True)
    summary = {'outcome':'SWEEP_FINISHED', 'phases':[]}
    def save():
        (root/'full_sweep.json').write_text(json.dumps(summary, indent=2))
    try:
        for phase in (PHASES if group == 'ALL' else [group]):
            if db.occupied() >= 380_000_000 or db.storage() >= 400_000_000:
                summary['outcome'] = 'STORAGE_GUARD'; break
            args = PHASES[phase].copy()
            if phase == 'MARKET': args += ['--mode', market_mode]
            folder = root/REPORTS[phase] if phase in REPORTS else None
            if folder and (folder/'summary.json').exists():
                (folder/'summary.json').unlink()
            if folder and phase in ('CORE','EXTENDED') and (folder/'attempts.jsonl').exists():
                (folder/'attempts.jsonl').unlink()
            entry = {'phase':phase, 'status':'RUNNING'}
            summary['phases'].append(entry); save()
            result = execute([sys.executable, *args], check=False, timeout= {'CORE':50,'EXTENDED':95,'MEMBERSHIP':40,'MARKET':80,'ASSETS':50,'INTELLIGENCE':15}[phase]*60)
            if folder and folder.exists():
                import shutil
                shutil.copytree(folder, root/('sweep_'+phase.lower()), dirs_exist_ok=True)
            report = json.loads((folder/'summary.json').read_text()) if folder and (folder/'summary.json').exists() else {}
            entry.update(status=report.get('outcome','FINISHED'), returncode=result.returncode)
            if result.returncode or entry['status'] in STOP:
                summary['outcome']='STOPPED'; save(); return 1
            if entry['status'] in ('TIME_LIMIT_REACHED','CONTINUE') or report.get('unattempted_targets'):
                summary['outcome']='CONTINUATION_REQUIRED'
            save()
        return 0
    except Exception:
        summary['outcome']='ERROR'; raise
    finally:
        save()

if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser(); p.add_argument('--group', choices=['ALL',*PHASES], default='ALL'); p.add_argument('--market-mode',default='NORMAL',choices=['NORMAL','FAILED_ONLY','MISSING_ONLY','FAILED_AND_MISSING']); a=p.parse_args()
    sys.exit(run(a.group,a.market_mode))
