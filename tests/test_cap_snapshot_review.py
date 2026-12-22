import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from cap_snapshot_review import verified_split


class SplitReview(unittest.TestCase):
    def setUp(self):
        self.contract = dict(FRAN='ABC', FG='x', DATE='8/1/2026 12:00:00',
                             SALARY='3.10', YEARS='2', PLAYER='Test Player', CONTRACT='rookie')
        self.row = ['', '8/1/2026', 'ABC', 'T. Player', '$3.10', '2', 'rookie',
                    '$3.26', '$3.25', '', '', 'x', '', '', '', '', '', 'x', '']
        self.drop = dict(amount='3.10', description='T. Player - 2 yrs at $3.10 mil dropped 8/1/26 - rookie')
        self.rows = [self.row]
        self.ledger = [self.drop]

    def accepted(self, gap='.16'):
        return verified_split('2026', 'ABC', self.ledger, self.rows, [self.contract], Decimal(gap))

    def test_odd_cent_and_unrelated_charges(self):
        self.assertTrue(self.accepted())
        for charge in ['5.12', '-1.23']:
            other = self.row.copy()
            other[3], other[7] = 'Other', charge
            self.rows.append(other)
            self.ledger.append(dict(amount=charge, description='Other'))
            self.assertTrue(self.accepted())
        other[7] = '-1.22'
        self.assertFalse(self.accepted('.17'))

    def test_ambiguous_drop(self):
        self.ledger.append(self.drop)
        self.rows.append(self.row)
        self.assertFalse(self.accepted('.32'))

    def test_controls(self):
        for col, value in [(8, '3.24'), (14, 'x'), (17, ''), (4, '3.11'), (6, 'different')]:
            with self.subTest(col=col):
                self.rows = [self.row.copy()]
                self.rows[0][col] = value
                self.assertFalse(self.accepted())

    def test_cutoff(self):
        self.contract['DATE'] = '11/26/2026 11:30:33'
        self.row[1] = '11/26/2026'
        self.drop['description'] = self.drop['description'].replace('8/1/26', '11/26/26')
        self.assertFalse(self.accepted())
