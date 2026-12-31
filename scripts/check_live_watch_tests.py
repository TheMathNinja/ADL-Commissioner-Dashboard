"""Run the watcher's declared tests without collecting or publishing live data."""
import argparse
import ast
from pathlib import Path
import shlex
import subprocess
import sys

import yaml
from sync_live_display_contract import read_contract, synchronize


def test_commands(repo):
    workflow = yaml.safe_load((repo / '.github/workflows/live_bonus_watch.yml').read_text(encoding='utf-8'))
    commands = []
    for step in workflow['jobs']['watch']['steps']:
        for line in step.get('run', '').splitlines():
            if not line.strip().startswith(('python3 -m unittest ', 'node tests/')):
                continue
            args = shlex.split(line.strip())
            if args[:6] == ['python3', '-m', 'unittest', 'discover', '-s', 'tests']:
                if len(args) not in (8, 9) or args[6] != '-p' or (len(args) == 9 and args[8] != '-v'):
                    raise ValueError('Unsupported unittest command: ' + line)
                test = args[7]
                if Path(test).name != test or not test.startswith('test_') or not test.endswith('.py'):
                    raise ValueError('Invalid test filename: ' + test)
                args[0] = sys.executable
            elif len(args) == 2 and args[0] == 'node' and args[1].startswith('tests/test_') and args[1].endswith('.cjs') and '..' not in args[1]:
                pass
            else:
                raise ValueError('Unsupported test command: ' + line)
            commands.append(args)
    if not commands:
        raise ValueError('No Live Bonus Game Watch tests found')
    return commands


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('repositories', nargs='+', type=Path)
    args = parser.parse_args()
    contract = read_contract()
    reference = None
    for repo in args.repositories:
        synchronize(repo, contract)
        history = Path(__file__).resolve().parents[1] / 'contracts/player_history.json'
        if (repo / 'tests/fixtures/player_history.json').read_text() != history.read_text():
            raise SystemExit('Player history contract drift')
        subprocess.run(['node', 'tests/test_player_history.cjs'], cwd=repo, check=True)
        pregame = history.with_name('pregame.json')
        if (repo / 'tests/fixtures/pregame.json').read_text() != pregame.read_text():
            raise SystemExit('Pregame contract drift')
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                        '-p', 'test_pregame.py'], cwd=repo, check=True)
        scores = Path(__file__).resolve().parents[1] / 'contracts/postseason_scores.json'
        if (repo / 'tests/fixtures/postseason_scores.json').read_text() != scores.read_text():
            raise SystemExit('Postseason scoring contract drift')
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                        '-p', 'test_postseason_scores.py'], cwd=repo, check=True)
        reviewed = history.with_name('test_mfl_changes.py')
        if (repo / 'tests/test_mfl_changes.py').read_bytes() != reviewed.read_bytes():
            raise SystemExit('MFL Site News reconciliation contract drift')
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                        '-p', 'test_mfl_changes.py'], cwd=repo, check=True)
        reviewed = history.with_name('test_audit_thursday.py')
        if (repo / 'tests/test_audit_thursday.py').read_bytes() != reviewed.read_bytes():
            raise SystemExit('MFL Site News reconciliation contract drift')
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                        '-p', 'test_audit_thursday.py'], cwd=repo, check=True)
        reviewed = history.with_name('test_weekly_scoring_audit.py')
        if (repo / 'tests/test_weekly_scoring_audit.py').read_bytes() != reviewed.read_bytes():
            raise SystemExit('Weekly score reconciliation contract drift')
        subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                        '-p', 'test_weekly_scoring_audit.py'], cwd=repo, check=True)
        # Both workers must handle the same forecast gaps and publication races.
        tree = ast.parse((repo / 'scripts/collect_live_bonus.py').read_text())
        shared = {node.name: ast.dump(node) for node in tree.body
                  if isinstance(node, ast.FunctionDef) and node.name in
                  {'usable_forecast', 'snapshot_advances', 'publish'}}
        if len(shared) != 3 or (reference is not None and shared != reference):
            raise SystemExit('Live publication contract differs between GM dashboards')
        reference = shared
    for repo in args.repositories:
        for command in test_commands(repo):
            print(f'{repo.name}: {shlex.join(command)}', flush=True)
            subprocess.run(command, cwd=repo, check=True)
