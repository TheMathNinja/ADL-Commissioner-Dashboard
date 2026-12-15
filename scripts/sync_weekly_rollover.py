"""ADL owns the common weekly scripts. FAFL runs a verified local copy."""
import argparse
from pathlib import Path

FILES = ('scripts/score_readiness.py', 'scripts/score_corrections.py',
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
