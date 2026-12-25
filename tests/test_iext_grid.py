import unittest

from scripts import sync_league_office_iext as sync


class ContractGridTest(unittest.TestCase):
    def test_growth_and_last_slot(self):
        filing = dict(conference="NFC", abbreviation="SEA", player="Example, Joe",
                      before=dict(salary=1, years=1), step=dict(years=3),
                      extensionWeek=15, sheetFifthYearOption=None,
                      sheetRanks=[["LB", 1, 2]] * 3)
        for end in (85, 120, 42):
            rows = [{}, {}] + [{"values": [sync.typed("Taken"), sync.typed("SEA"), {}, {}, {}, {}, sync.typed(1)]}] * (end-3)
            rows += [{"values": [{}, sync.typed("SEA")]}, {}, {"values": [{}]}, {"values": [sync.typed("footer")]}]
            grid = sync.contract_grid(rows)
            self.assertEqual(len(grid), end)
            self.assertEqual(sync.plan_rows(grid, filing, ["SEA"])[2], end-1)

    def test_single_gap_and_formula_slots_are_not_a_separator(self):
        formula = {"values": [{"userEnteredValue": {"formulaValue": '=""'}}]}
        afc = {"values": [{}] * 27 + [sync.typed("LAC")]}
        grid = sync.contract_grid([{}, {}, formula, formula, {}, afc, {}, {}])
        self.assertEqual(len(grid), 6)

    def test_missing_pair_fails_before_footer(self):
        footer = {"values": [{"effectiveValue": {"stringValue": "Visual Aid (WARNING)"}}]}
        for rows in ([{}, {}, {"values": [sync.typed(1)]}], [{}, {}, {}, footer, {}, {}]):
            with self.assertRaisesRegex(ValueError, "separator"):
                sync.contract_grid(rows)
