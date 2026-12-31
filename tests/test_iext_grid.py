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


class CapacityTest(unittest.TestCase):
    def setUp(self):
        self.filing = dict(conference="AFC", abbreviation="PIT", player="Example, Joe",
                           before=dict(salary=1, years=1), step=dict(years=3),
                           extensionWeek=16, sheetFifthYearOption=None, sheetRanks=[["LB", 1, 2]]*3)
        self.order = ["CLE", "PIT", "HOU", "IND"]
        self.raw = [{}, {}] + [self.row(t, True) for t in self.order] + [
            self.row("IND", False), {}, {}, {"values":[sync.typed("footer")]}]

    def row(self, team, filled):
        cells = [{} for _ in range(51)]
        for col in sync.GREEN:
            cells[26+col] = {"effectiveFormat":{"backgroundColor":{"green":1}}}
        for col in sync.FORMULAS:
            cells[26+col] = {"userEnteredValue":{"formulaValue":"=1"}}
        cells[27].update(sync.typed(team))
        if filled:
            cells[26].update(sync.typed("Existing"))
        return {"values":cells}

    def test_remote_slot_preserves_all_other_addresses(self):
        grid, mapping = sync.conference_grid(self.raw, 26)
        old, new, i = sync.plan_rows(grid, self.filing, self.order, checked=True)
        self.assertEqual(mapping[i], 6)
        self.assertEqual(old[:-1], new[:-1])
        changes = sync.sheet_changes(grid, 354610340, 26, old, new)
        self.assertTrue(changes)
        for change in changes:
            req = change["updateCells"]
            self.assertEqual(req["start"]["rowIndex"], 6)
            j = req["start"]["columnIndex"]
            self.assertIn(j-26, sync.GREEN)
            grid[i][j].update(req["rows"][0]["values"][0])
        before, after, _ = sync.plan_rows(grid, self.filing, self.order, checked=True)
        self.assertEqual(before, after)

    def test_sort_remote_slot_by_summary_without_moving_formulas(self):
        grid, positions = sync.conference_grid(self.raw, 26)
        positions[-1] = 101
        grid[4][49]["note"] = "HOU salary"
        old, plan, index = sync.plan_rows(grid, self.filing, self.order, checked=True)
        new, row, sources, changes = sync.ordered_changes(
            grid, positions, 354610340, 26, old, plan, index, self.order)
        self.assertEqual([r[1] for r in new], ["CLE", "PIT", "PIT", "HOU", "IND"])
        self.assertEqual(row, 4)
        import copy
        after = copy.deepcopy(grid)
        for request in changes:
            item = request["updateCells"]
            col = item["start"]["columnIndex"]
            self.assertGreaterEqual(col, 26)
            self.assertIn(item["fields"], ["note", "userEnteredValue"])
            if item["fields"] != "note":
                self.assertIn(col-26, sync.GREEN)
            cell = after[positions.index(item["start"]["rowIndex"])][col]
            cell.pop(item["fields"], None)
            cell.update(item["rows"][0]["values"][0])
        self.assertEqual(after[5][49]["note"], "HOU salary")
        sync.verify_order(grid, after, 26, new, sources, row)
        old, plan, index = sync.plan_rows(after, self.filing, self.order, checked=True)
        self.assertEqual(sync.ordered_changes(after, positions, 354610340, 26,
                                             old, plan, index, self.order)[-1], [])
        after[5][49]["effectiveValue"] = {"numberValue": 999}
        with self.assertRaisesRegex(ValueError, "calculation"):
            sync.verify_order(grid, after, 26, new, sources, row)

    def test_block_incompatible_formula(self):
        grid, positions = sync.conference_grid(self.raw, 26)
        grid[4][49]["userEnteredValue"] = {"formulaValue": "=99"}
        old, new, row = sync.plan_rows(grid, self.filing, self.order, checked=True)
        with self.assertRaisesRegex(ValueError, "formulas differ"):
            sync.ordered_changes(grid, positions, 354610340, 26, old, new, row, self.order)

    def test_no_bad_template(self):
        self.raw[6]["values"][49] = {}
        with self.assertRaisesRegex(ValueError, "formula-ready"):
            sync.plan_rows(sync.contract_grid(self.raw), self.filing, self.order, checked=True)

    def test_append_only_below_footer(self):
        self.raw[6] = self.row("IND", True)
        grid, _ = sync.conference_grid(self.raw, 26)
        with self.assertRaises(sync.FullGrid):
            sync.plan_rows(grid, self.filing, self.order, checked=True)
        req = sync.append_slot(354610340, 101, grid, 26, "PIT")
        self.assertEqual(req[0]["appendDimension"]["length"], 1)
        formulas = set()
        for item in req[1:]:
            if "copyPaste" in item:
                cp = item["copyPaste"]
                dest = cp["destination"]
                self.assertEqual(dest["startRowIndex"], 101)
                self.assertGreaterEqual(dest["startColumnIndex"], 26)
                self.assertNotEqual(cp["pasteType"], "PASTE_NORMAL")
                if cp["pasteType"] == "PASTE_FORMULA":
                    formulas.update(range(dest["startColumnIndex"]-26, dest["endColumnIndex"]-26))
            else:
                self.assertEqual(item["updateCells"]["start"]["rowIndex"], 101)
        self.assertEqual(formulas, set(sync.FORMULAS))
        extra = self.row("PIT", False)
        extra["values"][25] = sync.typed(sync.OVERFLOW)
        raw = self.raw + [{}]*(101-len(self.raw)) + [extra]
        grid, mapping = sync.conference_grid(raw, 26)
        i = sync.plan_rows(grid, self.filing, self.order, checked=True)[2]
        self.assertEqual(mapping[i], 101)
        self.assertNotIn(101, sync.conference_grid(raw, 0)[1])

    def test_private_route_and_old_review_protection(self):
        from unittest.mock import Mock, patch
        self.assertFalse(sync.capacity_retry(self.filing))
        mail = Mock()
        with patch.dict("sys.modules", {"send_plain_email":mail}):
            sync.alert(self.filing, "test")
        payload = mail.send_payload.call_args.args[0]
        self.assertEqual(payload["to"], ["fili.mikey@gmail.com"])
        self.assertFalse(set(payload) & {"cc","bcc"})
