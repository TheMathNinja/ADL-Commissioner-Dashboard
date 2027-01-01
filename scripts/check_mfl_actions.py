"""GitHub Actions MFL contract. Called by the four-repository automation gate."""
from pathlib import Path
import re

# Each entry counts operational steps only. Reusable calls forward a named
# secret separately. A local run still uses the standalone job budget.
REQUIRED = {
    'ADL-Commissioner-Dashboard': {
        'apply-cap-correction': (3, 3),
        'apply-manual-saladj-rows': (1, 1),
        'bateman-saladj': (1, 1),
        'automation-preflight': (6, 6),
        'commissioner-alert-email-test': (1, 1),
        'daily-commissioner-alerts': (3, 3),
        'email_adl_deposit_draft': (1, 0),
        'email_weekly_completion': (1, 0),
        'email_workflow_failures': (3, 0),
        'fafl-inactivity-watch': (1, 0),
        'guardian_fallback': (1, 0),
        'inspect-adl-mfl-owner-pilot': (1, 0),
        'league-office-mfl-renewal': (1, 0),
        'lineup-designation-snapshots': (1, 1),
        'live-commissioner-alert-dry-run': (1, 1),
        'mfl-poll-page-probe': (1, 1),
        'nfl-contract-activity': (1, 0),
        'offseason-inactivity-monitor': (1, 1),
        'resend-commissioner-error-checker': (2, 2),
        'resend-saladj-digest': (1, 1),
        'sync-league-office-iext': (1, 0),
        'test-chicago-owner-add': (1, 0),
        'test_mfl_salary_noop_write': (1, 1),
        'update_dashboard': (5, 5),
        'waiver-cap-corrections': (1, 1),
        'weekly_salary_cap_accounting': (3, 3),
    },
    'Chicago-Bears-Lineup-Guardian': {
        'guardian-coverage': (1, 0),
        'guardian': (1, 0),
        'initial-lineup': (1, 0),
        'model_contract_preflight': (1, 0),
        'nfc-replacement': (1, 0),
        'preflight': (1, 0),
        'renew_mfl_sessions': (1, 0),
        'sync_chi_team_tools': (2, 0),
    },
    'ADL-GM-Dashboard': {
        'audit_thursday_bonus': (3, 0),
        'audit_thursday_scores': (1, 0),
        'backfill_postseason_records': (1, 0),
        'gameday_order': (1, 0),
        'check_ext_rosters': (1, 0),
        'deploy_dashboard': (1, 1),
        'live_bonus_watch': (1, 0),
        'poll_preliminary_scores': (1, 0),
        'poll_score_corrections': (1, 0),
        'rebuild_playoff_model': (4, 2),
        'reconcile_divisional': (2, 0),
        'refresh_chi_play_probability': (1, 0),
        'refresh_extension_calculator': (21, 6),
        'refresh_matchup_editorial': (1, 0),
        'refresh_player_photos': (1, 0),
        'refresh_rosters': (3, 3),
        'renew_mfl_sessions': (1, 0),
        'repair_payouts': (1, 0),
        'verify_bonus_mfl': (1, 0),
        'reconcile_bonus': (1, 0),
        'weekly_matchups': (2, 0),
        'verify_mfl_coordinator': (2, 1),
    },
    'FAFL-GM-Dashboard': {
        'audit_thursday_bonus': (3, 0),
        'audit_thursday_scores': (1, 0),
        'backfill_postseason_records': (1, 0),
        'gameday_order': (1, 0),
        'live_bonus_watch': (1, 0),
        'poll_preliminary_scores': (1, 0),
        'poll_score_corrections': (1, 0),
        'rebuild_bonus_games': (1, 0),
        'refresh': (19, 0),
        'refresh_gotw_swing': (1, 0),
        'refresh_matchup_editorial': (1, 0),
        'repair_payouts': (1, 0),
        'verify_bonus_mfl': (1, 0),
        'reconcile_bonus': (1, 0),
        'weekly_matchups': (2, 0),
    },
}
SECRET = 'MFL_ACTIONS_TOKEN: '+'$'+'{{ secrets.MFL_ACTIONS_TOKEN }}'
PROFILE = 'R_PROFILE_USER: '+'$'+'{{ github.workspace }}/scripts/mfl_actions.R'
ORIGIN = 'https://league-mfl-budget.fili-mikey.workers.dev/'


def audit_mfl_actions(roots: dict[str, Path]) -> list[str]:
    errors = []
    clients = {}
    for name, workflows in REQUIRED.items():
        root = roots[name]
        for flow, (count, profiles) in workflows.items():
            path = root / '.github/workflows' / (flow + '.yml')
            source = path.read_text(encoding='utf-8') if path.exists() else ''
            steps = re.findall(r'(?ms)^      - .*?(?=^      - |^  \w|\Z)', source)
            selected = [step for step in steps if SECRET in step]
            if (len(selected) != count or sum(PROFILE in s for s in selected) != profiles
                    or any('run:' not in s or 'uses:' in s for s in selected)
                    or source.count(SECRET) != count + source.count('uses: ./.github/workflows/live_bonus_watch.yml')):
                errors.append(f'{name}/{flow} must coordinate its MFL steps with a step-scoped secret')
            if flow == 'live_bonus_watch' and 'secrets:\n      MFL_ACTIONS_TOKEN:\n        required: true' not in source:
                errors.append(f'{name} must require the coordinator for rollover watches')
            if flow in ('refresh_extension_calculator', 'refresh') and 'secrets:\n      '+SECRET not in source:
                errors.append(f'{name} must forward the coordinator secret for rollover')
        paths = ['scripts/mfl_budget.py']
        if any(v[1] for v in workflows.values()):
            paths.append('scripts/mfl_actions.R')
        if name in ('Chicago-Bears-Lineup-Guardian', 'ADL-Commissioner-Dashboard'):
            paths.append(('src' if name.startswith('Chicago') else 'scripts')+'/actions-shared.mjs')
        for rel in paths:
            path = root / rel
            text = path.read_text(encoding='utf-8') if path.exists() else ''
            if (ORIGIN.rstrip('/') not in text or 'MFL_ACTIONS_TOKEN' not in text
                    or 'permit' not in text or 'report' not in text
                    or clients.setdefault(path.name, text) != text):
                errors.append(f'{name}/{rel} missing or out of sync with the MFL Actions contract')
    return errors
