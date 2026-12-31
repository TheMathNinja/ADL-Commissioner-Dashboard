import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from weekly_scoring_audit import collect

class AuditTest(unittest.TestCase):
    def test_receipt_uses_official_total_and_counts_incomplete_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root/'artifacts/top-performance-cache'
            cache.mkdir(parents=True)
            labels = root/'data/trophy_room/mfl-stat-labels.json'
            labels.parent.mkdir(parents=True)
            labels.write_text(json.dumps(dict(PD='Passes defended',ICY='Return')))
            for league,lid in [('ADL','60206'),('FAFL','22686')]:
                players = [dict(id=k,position='DT',name='Player') for k in ['16233','2','3']]
                (cache/f'2026-players-{lid}.json').write_text(json.dumps(dict(players=dict(player=players))))
                rules = [dict(event=k,range='0-100',points=v) for k,v in [('PD','*3'),('ICY','*0.1')]]
                (cache/f'{league}-2026-rules.json').write_text(json.dumps(dict(rules=dict(positionRules=[dict(positions='DT',rule=rules)]))))
                (cache/'mfl-events-2026-13.txt').write_text('16233|PD 12|ICY 6\n2|PD 1\n3|PD bad\n')
                snapshot=dict(week=13,season=2026,league_id=lid,digest='x',scores={'16233':'33.6','2':'3','3':'0','4':'4'})
                result=collect(root,lid,2026,13,snapshot)
                self.assertEqual((result['checked'],result['available']),(2,4))
                self.assertEqual(result['differences'],[dict(name='Player',id='16233',official=33.6,calculated=36.6,difference=3)])
                self.assertEqual(snapshot['scores']['16233'],'33.6')
                with self.assertRaises(ValueError):
                    collect(root,lid,2026,14,snapshot)


class NoticeTest(unittest.TestCase):
    def compare(self, score, suffix='', label='Passes Defended'):
        from weekly_scoring_audit import diagnose, audit
        scores={'14170':score}
        players={'14170':dict(name='Bush, Devin',position='LB')}
        events='14170|TK 5'+suffix
        rules=dict(positionRules=[dict(positions='LB',rule=[
            dict(event=k,range='0-100',points=v) for k,v in [('TK','*1.1'),('PD','*3')]])])
        labels=dict(TK='Tackles',PD='Passes defended')
        rows=audit(scores,players,events,rules,labels)['differences']
        return diagnose(scores,players,events,rules,labels,{'devinbush':[(label,0,1)]},
                        rows,2026,'60206',11)

    def test_compare_original_corrected_and_live_points(self):
        for score, group in [(5.5,'missingFromMFL'),(8.5,'eventFeedOnly'),(6,'unexplained')]:
            result=self.compare(score)
            self.assertEqual([k for k,v in result.items() if v],[group])
            self.assertEqual(result[group][0]['id'],'14170')
        self.assertFalse(any(self.compare(8.5,'|PD 1').values()))
        self.assertTrue(self.compare(5.5,'|PD 1')['missingFromMFL'])

    def test_reject_ambiguous_or_conflicting_evidence(self):
        for result in [self.compare(5.5,label='Fumbles'),self.compare(5.5,'|PD 2'),
                       self.compare(5.5,'\n14170|TK 5')]:
            self.assertTrue(result['unverifiedNotices'])
            self.assertFalse(result['missingFromMFL'])
