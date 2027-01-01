"""ADL owns the common weekly scripts. FAFL runs a verified local copy."""
import argparse
from pathlib import Path

FILES = ('scripts/BonusMFL.gs', 'scripts/bonus_plan.cjs', 'scripts/reconcile_bonus.py',
         'scripts/mfl_standings.py', 'tests/test_reconcile_bonus.py',
         'scripts/score_readiness.py', 'scripts/score_corrections.py',
         'scripts/preview.py', 'scripts/write_mfl.py',
         'tests/test_score_read_transport.py', 'tests/test_schedule_session.py')

def check(adl, fafl, write=False):
    errors = []
    for path in FILES:
        source, target = adl/path, fafl/path
        if write:
            target.write_bytes(source.read_bytes())
        if not target.is_file() or source.read_text() != target.read_text():
            errors.append(f'Weekly rollover differs in {path}. Review ADL and sync FAFL.')
    for league, root in [('ADL', adl), ('FAFL', fafl)]:
        workflows = root/'.github/workflows'
        nightly = workflows/'reconcile_bonus.yml'
        worker = (workflows/'verify_bonus_mfl.yml').read_text()
        plan = nightly.read_text() if nightly.is_file() else ''
        group = next((line for line in worker.splitlines() if line.startswith('  group:')), None)
        if (not group or group not in plan.splitlines() or 'cancel-in-progress: false' not in plan
                or '  schedule:' not in plan or "github.event_name == 'schedule' || inputs.apply" not in plan
                or f'reconcile_bonus.py --league {league}' not in plan
                or f'sync_bonus_mfl.py --league {league} --reconcile' not in worker
                or 'tests.test_reconcile_bonus' not in worker):
            errors.append(f'{league}: late Bonus Games and weekly sync must use one serialized, verified writer')
    return errors

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('adl', type=Path)
    parser.add_argument('fafl', type=Path)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    errors = check(args.adl, args.fafl, args.write)
    if errors:
        raise SystemExit('\n'.join(errors))
