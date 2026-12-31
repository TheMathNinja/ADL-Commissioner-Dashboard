import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from audit_thursday import notices, compare_changes, check_teams


class ThursdayAudit(unittest.TestCase):
    news = """<th>Stat Changes for Week #11 (Published Wednesday)</th>
    <td><li>Devin Bush: from 0 to 1 Passes Defended.</li></td>"""

    def compare(self, applied, nfl):
        errors = []
        feed = ({}, {'g': {'def_pass_defended': nfl}}, {'devinbush': {'g'}}, Counter())
        compare_changes(notices(self.news, 11), {'p': 5.5},
                        {'p': {'name': 'Bush, Devin'}}, {'p': {'TK': '5'}},
                        applied, feed, errors)
        return errors

    def test_unchanged_score_cannot_hide_unapplied_notice(self):
        self.assertIn('not verified', self.compare({}, 1)[0])
        self.assertEqual(self.compare({'p': {}}, 1), [])

    def test_nfl_disagreement_even_if_mfl_applied(self):
        self.assertIn('nflverse', self.compare({'p': {}}, 0)[0])

    def test_missing_or_unparsed_news(self):
        for news in ['', self.news.replace('</td>', '<li>New category</li></td>')]:
            with self.assertRaises(ValueError):
                notices(news, 11)

    def test_bench_mismatch_even_if_team_totals_match(self):
        result = dict(id='t', starters='a', score=0, player=[
            dict(id='a', status='starter', score=0), dict(id='b', status='bench', score=0)])
        team = dict(id='t', score=0, starters=[dict(id='a', score=0)], bench=[dict(id='b', score=0)])
        errors = []
        check_teams({'franchise':[result]}, {'teams':[team]}, {'a':0,'b':1}, errors)
        self.assertTrue(any('t/b' in e for e in errors))
        self.assertIn('Incomplete 32-team coverage', errors)
