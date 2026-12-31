import os
import sys
from email import policy
from email.parser import BytesParser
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
        with patch.object(deposits, 'verified_profiles', return_value={'U4JQ0T3NZ':{}}) as verify:
            routes = deposits.routes([franchise], {'0005':'CHI'}, {})
            self.assertEqual(routes['CHI'], deposits.Recipient(deposits.draft.OWNER, 'U4JQ0T3NZ', 'there'))
            self.assertEqual(verify.call_args.args[2], ['one@example.org', 'two@example.org'])
            verify.return_value = {'U00000000':{}}
            with self.assertRaises(ValueError):
                deposits.routes([franchise], {'0005':'CHI'}, {})

    def test_first_names(self):
        name = deposits.first_name
        self.assertEqual(name({'first_name':'Sam', 'real_name':'Samuel Test'}, {}), 'Sam')
        self.assertEqual(name({'real_name':'Robin T (SEA)'}, {}), 'Robin')
        self.assertEqual(name({}, {'owner_name':"Last, Jean-Luc"}), 'Jean-Luc')
        self.assertEqual(name({'first_name':'<@U123>'}, {'owner_name':'BUF'}), 'there')

    def example(self, amount):
        due = datetime(2027, 1, 3, 13, tzinfo=deposits.ET)
        return deposits.notice('Alex', 2027, {'CY':'114 active roster contract years (over 100)'},
                               Decimal(125), Decimal(amount), due, 'https://example.org/pay')

    def test_private_delivery_and_replay(self):
        accepted = set()
        def once(key, send):
            if key not in accepted:
                send()
                accepted.add(key)
                return True
            return False
        message = self.example(245)
        with patch.object(deposits, 'deliver', once), patch.object(deposits, 'dm') as dm, \
                patch.object(deposits.draft.mail, 'send_email') as email:
            for _ in range(2):
                deposits.send(2027, 'BUF', message,
                              {'BUF': deposits.Recipient('owner@example.org','b','Alex'),
                               'CHI': deposits.Recipient('c@example.org','c','Mike')})
            email.assert_called_once_with(message.subject, message.email_html,
                                          'adl-week16-deposit:2027:BUF:email', to='owner@example.org',
                                          cc=deposits.draft.OWNER, html=True)
            self.assertEqual(accepted, {'adl-week16-deposit:2027:BUF:'+channel
                                        for channel in ('email','dm','copy')})
            text = f'*{message.subject}*\n\n{message.slack_text}'
            self.assertEqual([c.args for c in dm.call_args_list],
                             [('b', text),('c', 'Commissioner copy for BUF\n'+text)])

    def test_year_and_withholding(self):
        with self.assertRaises(ValueError):
            deposits.payment_link('=HYPERLINK("https://www.leaguesafe.com/join/123/analytics-dynasty-league-2027","2027")', 2028, 125)
        for earnings in (0, 124, 125, 245):
            msg = self.example(earnings)
            self.assertEqual(msg.subject, 'ADL 2027 league fee deposit due January 3')
            for body in (msg.email_html, msg.slack_text):
                self.assertIn('Hi Alex,', body)
                self.assertEqual('winnings' in body, earnings >= 125)
                self.assertEqual('apply $125' in body, earnings >= 125)
                self.assertIn('is due Sunday, January 3, 2027 at 1:00 PM ET.', body)
                self.assertEqual(body.count('https://'), 2)
                self.assertNotIn('Payouts:', body)
                self.assertNotIn('nonrefundable', body)
            self.assertIn(f'<{deposits.draft.SECTION}|ADL § XIV-D>', msg.slack_text)
            self.assertIn('<https://example.org/pay|$125 deposit>', msg.slack_text)
            self.assertTrue(msg.slack_text.endswith('Please reach out with any questions you may have.\n'
                                                    'Thanks!\nThe ADL Commissioners'))

    def test_actual_email_mime_with_no_network(self):
        msg = self.example(0)
        mail = deposits.draft.mail
        with patch.dict(os.environ, ADL_ALERT_EMAIL_FROM='sender@example.org',
                        ADL_SMTP_SERVER='smtps://smtp.example.org:465',
                        ADL_SMTP_USERNAME='test', ADL_SMTP_PASSWORD='test'), \
                patch.object(mail.smtplib,'SMTP_SSL'), patch.object(mail,'send_message_with_retries') as out:
            mail.send_email(msg.subject, msg.email_html, 'test', to='gm@example.org',
                            cc='commissioner@example.org', html=True)
        parsed = BytesParser(policy=policy.default).parsebytes(out.call_args.args[1].as_bytes())
        self.assertEqual(parsed['Cc'], 'commissioner@example.org')
        self.assertEqual(parsed.get_content_type(), 'text/html')
        self.assertEqual(parsed.get_content_charset(), 'utf-8')
        html = parsed.get_content()
        self.assertIn(f'<a href="{deposits.draft.SECTION}">ADL § XIV-D</a>', html)
        self.assertIn('<a href="https://example.org/pay">$125 deposit</a>', html)
        self.assertIn('Thanks!<br>The ADL Commissioners', html)
