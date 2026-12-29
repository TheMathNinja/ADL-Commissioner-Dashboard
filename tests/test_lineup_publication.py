import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import lineup_publication as m

NOW = datetime(2026,12,29,7,tzinfo=timezone.utc)


def sample(week=17):
    reports = {key:dict(columns=['player','pos','pred_pts'],
                       rows=[dict(player='Example',pos='QB',pred_pts=0,mfl_id='12345')])
               for key in ('ADL_lineup','FAFL_lineup','ADL_allproj','FAFL_allproj')}
    return dict(snapshot=dict(week=week,season=2026,generatedAt=NOW.isoformat(),reports=reports),
                job=dict(week=17,status='completed'))


class Publication(unittest.TestCase):
    def test_calendar_and_unsupported_week(self):
        self.assertEqual(m.period(NOW-timedelta(hours=2,seconds=1))[0],16)
        self.assertEqual(m.period(NOW-timedelta(hours=2))[0],17)
        self.assertIsNone(m.period(NOW+timedelta(days=7)))

    def test_invalid_or_one_league_only(self):
        self.assertFalse(m.missing(sample(),17,NOW))
        for key in ('ADL_lineup','FAFL_allproj'):
            for value in (None,'NaN',True,''):
                data = sample()
                data['snapshot']['reports'][key]['rows'][0]['pred_pts'] = value
                self.assertEqual(m.missing(data,17,NOW),[key.split('_')[0]])
        for key,value in [('season',2025),('generatedAt','bad'),('restored', True),
                          ('generatedAt','2026-12-29T04:59:59Z'),('week',16)]:
            data = sample()
            data['snapshot'][key] = value
            self.assertEqual(m.missing(data,17,NOW),list(m.LEAGUES))

    def test_neither_completed_nor_running_proves_publication(self):
        for phase in ('running','completed','queued','failed'):
            state, report, data = {}, Mock(), sample(16)
            data['job']['status'] = phase
            fetch = Mock(return_value=data)
            for minute in (0,5,30,65):
                m.review(state,NOW+timedelta(minutes=minute),report,fetch)
            self.assertEqual(fetch.call_count,3)
            report.assert_called_once_with(17,['ADL','FAFL'],phase)
            self.assertNotIn('Example',str(state))

    def test_unavailable_is_distinct_and_success_clears_episode(self):
        report, state = Mock(), {}
        for minute in (0,70):
            m.review(state,NOW+timedelta(minutes=minute),report,Mock(side_effect=TimeoutError()))
        report.assert_called_once_with(17,['ADL','FAFL'],'unavailable')
        m.review(state,NOW+timedelta(minutes=95),report,sample)
        self.assertFalse(state['lineup_publication']['gap'])
        self.assertNotIn('opened',state['lineup_publication'])

    def test_rollover_grace_and_recovery_before_notice(self):
        state, report = {}, Mock()
        for minute in (5,80):
            m.review(state,NOW+timedelta(minutes=minute-120),report,lambda:sample(16))
        m.review(state,NOW,report,sample)
        report.assert_not_called()

    def test_partial_display_and_legitimate_zero(self):
        data = sample()
        reports = data['snapshot']['reports']
        row = dict(player='Second',pos='WR',mfl_id='4567',pred_pts=None)
        reports['ADL_lineup']['rows'].append(row)
        self.assertEqual(m.missing(data,17,NOW),['ADL'])
        row['pred_pts'] = 0
        self.assertEqual(m.missing(data,17,NOW),['ADL'])
        reports['ADL_allproj']['rows'].append(row.copy())
        self.assertEqual(m.missing(data,17,NOW),[])
        reports['ADL_lineup']['rows'].append(row.copy())
        self.assertEqual(m.missing(data,17,NOW),['ADL'])

    def test_export_timeout_is_actionable_even_before_notification(self):
        state, report, data = {}, Mock(), sample(16)
        data['job'].update(status='failed',error='Week 17 projection export failed after three attempts: TimeoutExpired')
        m.review(state,NOW,report,lambda:data)
        self.assertEqual(state['lineup_publication']['cause'],'weekly-export-timeout')
        self.assertEqual(state['lineup_publication']['affected'],['ADL','FAFL'])
        report.assert_not_called()
        data['job']['error']='PRIVATE'
        m.review(state,NOW+timedelta(minutes=21),report,lambda:data)
        self.assertNotIn('cause',state['lineup_publication'])
        self.assertNotIn('PRIVATE',str(state))
