import sys
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import adl_week16_deposits as deposits


class Week16(unittest.TestCase):
    def test_strict_limits(self):
        self.assertEqual(deposits.criteria([1, 1, 0]*2, 100, 24.4, 24.4), (6, {}))
        _, reasons = deposits.criteria([0]*6, 101, 24.41, 24.4)
        self.assertEqual(list(reasons), ['DC', 'CY', 'CP'])

    def test_active_only(self):
        codes = {code: code for code in deposits.MFL_TEAMS}
        rows = [dict(FRANCHISE=code, YEARS=1, ROSTER=kind) for code in codes
                for kind in ('ACTIVE_ROSTER', 'TAXI_SQUAD', 'INJURED_RESERVE')]
        self.assertEqual(set(deposits.active_years(rows, codes).values()), {1})

    def test_paid_and_multiple_triggers(self):
        book = Mock()
        rows = [[2027]+['']*14+['Deposit Paid', 2027], []]
        years = dict.fromkeys(deposits.MFL_TEAMS, 101)
        picks = {code: [1]*6 for code in years}
        for code in years:
            rows.append([code, *picks[code], 7, 'NO', 101, 'YES', 30, 'YES',
                         'YES', 'CY, CP', int(code != 'SEA'), 30])
        book.get.return_value = rows, [[244]], [['2026 PEN','2027 PEN']], [['2026 PEN','2027 PEN']]
        self.assertEqual(list(deposits.reconcile(book, 2026, years, picks, True)), ['SEA'])
        book.update.assert_not_called()
        rows[2][10] = 'NO'
        with self.assertRaises(ValueError):
            deposits.reconcile(book, 2026, years, picks, True)

    def test_commissioner_aliases_are_verified_before_using_one_copy_address(self):
        franchise = dict(id='0005', email='one@example.org;two@example.org')
        with patch.object(deposits, 'verified_users', return_value=['U4JQ0T3NZ']) as verify:
            routes = deposits.routes([franchise], {'0005':'CHI'}, {})
            self.assertEqual(routes['CHI'], (deposits.draft.OWNER, 'U4JQ0T3NZ'))
            self.assertEqual(verify.call_args.args[2], ['one@example.org', 'two@example.org'])
            verify.return_value = ['U00000000']
            with self.assertRaises(ValueError):
                deposits.routes([franchise], {'0005':'CHI'}, {})

    def test_private_delivery_and_replay(self):
        accepted = set()
        def once(key, send):
            if key not in accepted:
                send()
                accepted.add(key)
                return True
            return False
        with patch.object(deposits, 'deliver', once), patch.object(deposits, 'dm') as dm, \
                patch.object(deposits.draft.mail, 'send_email') as email:
            for _ in range(2):
                deposits.send(2027, 'BUF', 'Subject', 'Body',
                              {'BUF': ('owner@example.org','b'), 'CHI': ('c@example.org','c')})
            self.assertEqual(email.call_count, 1)
            self.assertEqual(email.call_args.kwargs['cc'], deposits.draft.OWNER)
            self.assertEqual([args[0][0] for args in dm.call_args_list], ['b','c'])

    def test_year_and_withholding(self):
        with self.assertRaises(ValueError):
            deposits.payment_link('=HYPERLINK("https://www.leaguesafe.com/join/123/analytics-dynasty-league-2027","2027")', 2028, 125)
        due = datetime(2027, 1, 3, 13, tzinfo=deposits.ET)
        for earnings in (0, 124, 125, 245):
            _, body = deposits.notice('BUF', 2027, {'CY':'101 years'}, Decimal(125),
                                      Decimal(earnings), due, 'https://example.org/pay')
            self.assertEqual('instead ask' in body, earnings >= 125)
            self.assertIn('https://example.org/pay', body)
            self.assertIn('Sunday, January 3, 2027 at 1:00 PM ET', body)
