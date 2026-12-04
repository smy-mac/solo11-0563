"""Run the published exercises through the JSON CLI in separate temporary databases."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / 'fixtures'
REJECTIONS = {('mount-stale', '03-tune'): 'STALE_TUNE',
              ('joint-narrow', '03-tune'): 'STALE_TUNE',
              ('joint-capped', '02-retest'): 'NEEDS_SERVICE',
              ('joint-pass', '02-retest'): 'STALE_TUNE'}


def call(db, *args, reason=None):
    cmd = [sys.executable or str(Path(sys.prefix) / 'bin' / 'python3'), '-B', '-m', 'roofdamper', '--db', str(db), *map(str, args)]
    run = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    result = json.loads(run.stdout)
    status = 'OK' if reason is None else 'ERROR'
    if result['status'] != status or run.returncode != (reason is not None) or (
            reason is not None and result.get('reason') != reason):
        raise AssertionError((cmd, reason, result, run.stderr))
    return result


def exercise(db, group):
    call(db, 'init')
    files = sorted((FIXTURES / group).glob('*.json'))
    kind = json.loads(files[0].read_text())['kind']
    call(db, 'seed', files[0])
    steps = []
    for path in files[1:]:
        response = call(db, kind, path, reason=REJECTIONS.get((group, path.stem)))
        steps.append(dict(file=path.name, response=response, actual=call(db, 'show', group)))
    return dict(steps=steps, audit=call(db, 'audit', group))


def demo():
    from roofdamper.verify import verify, verify_recovery
    with TemporaryDirectory(prefix='roofdamper-') as tmp:
        results = {path.name: exercise(Path(tmp) / (path.name + '.sqlite'), path.name)
                   for path in sorted(FIXTURES.iterdir()) if path.is_dir()}
        verify(results)
        recovery = verify_recovery(Path(tmp) / 'recovery.sqlite')
    return {'status': 'OK', 'exercises': results, 'recovery': recovery}
