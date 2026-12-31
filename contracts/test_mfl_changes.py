import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from mfl_changes import parse_news, final_details

class Changes(unittest.TestCase):
    def setUp(self):
        self.news = parse_news("""<th>Stat Changes for Week #16 (Published Wednesday)</th>
          <td><li>Denzel Ward: from 0 to 1 Passes Defended.</li></td>
          <th>Other news</th><li>Denzel Ward: from 1 to 2 Tackles.</li>""")
        self.players = {'13707':dict(position='CB',name='Ward, Denzel')}
        self.rules = dict(positionRules=[dict(positions='CB',rule=[
            dict(event='PD',range='1-100',points='*4'),
            dict(event='TK',range='1-100',points='*1.2')])])

    def calculate(self, score, raw='13707|TK 2|TKD 2|Team CLE', week=16):
        scores = dict.fromkeys(self.players, score)
        return final_details(raw, self.news, scores, self.players, self.rules,
                             {'TK':'Tackles','PD':'Passes Defended'},2026,'22686',week)['13707']

    def test_confirmed_event_and_provenance(self):
        result = self.calculate(6.4)
        self.assertEqual(result['total'],6.4)
        self.assertEqual(result['siteNews']['rawTotal'],2.4)
        self.assertIn({'points':4,'event':'1 Passes Defended'},result['rows'])

    def test_special_teams_and_removal(self):
        self.news = {16:{'denzelward':[('Special Teams Tackles',1,0)]}}
        self.assertEqual(self.calculate(1.2,'13707|TK 2|TKD 1|Team CLE')['total'],1.2)

    def test_no_double_count_or_forced_balance(self):
        self.assertNotIn('siteNews',self.calculate(6.4,'13707|PD 1|TK 2|Team CLE'))
        self.assertNotIn('siteNews',self.calculate(2.4))
        self.assertEqual(self.calculate(7)['total'],2.4)
        self.assertEqual(self.calculate(6.4,week=15)['total'],2.4)
        self.players['2'] = self.players['13707']
        self.assertEqual(self.calculate(6.4)['total'],2.4)

    def test_missing_player_does_not_invent_an_event(self):
        self.assertEqual(final_details('99|Team CLE', self.news, {'13707':4}, self.players,
                         self.rules, {}, 2026, '22686', 16), {})

    def test_raw_read_can_be_repeated_without_duplicate_credit(self):
        from mfl_changes import corrected_events
        def apply(raw):
            return corrected_events(raw, self.news[16], {'13707':'4'}, self.players,
                                    self.rules, {'PD':'Passes Defended'}, 2026, '22686', 16)
        corrected, evidence = apply('13707|Team CLE')
        self.assertEqual(evidence['13707']['rawTotal'], 0)
        self.assertEqual(apply(corrected), (corrected, {}))
