import unittest
from sync_acc_hover import desired, plan, TABS

TEXT = "Original Y1: $2.17M  |  Accelerated Y2: $2.17M × 17/1 = $36.89M  |  Total: $39.06M"
NOTE = TEXT.replace("  |  ", "\n")


class Hover(unittest.TestCase):
    def test_lifecycle(self):
        cell = {"formattedValue": TEXT, "note": "Manual note"}
        cell["note"] = desired(cell)
        self.assertEqual(cell["note"], NOTE + "\n\nManual note")
        self.assertEqual(desired(cell), cell["note"])
        cell["formattedValue"] = "Auto ACC · " + TEXT.replace("39.06", "40.00")
        cell["note"] = desired(cell)
        self.assertEqual(cell["note"], "Auto ACC · " + NOTE.replace("39.06", "40.00") + "\n\nManual note")
        cell["formattedValue"] = ""
        self.assertEqual(desired(cell), "Manual note")
        self.assertEqual(desired({"note": NOTE}), "")
        with self.assertRaises(ValueError):
            desired({"effectiveValue": {"errorValue": {}}})

    def test_scope(self):
        doc = {"sheets": [{"properties": {"title": title, "sheetId": i},
            "data": [{"startColumn": 17, "rowData": [
                {"values": [{"formattedValue": "NOTES"}]}, {},
                {"values": [{"formattedValue": TEXT}]}]}]} for i, title in enumerate(TABS)]}
        self.assertEqual(len(plan(doc)), 2)
        for request in plan(doc):
            update = request["updateCells"]
            self.assertEqual(update["fields"], "note")
            self.assertEqual(update["start"]["columnIndex"], 17)
            self.assertEqual(update["start"]["rowIndex"], 2)
        doc["sheets"].pop()
        with self.assertRaises(ValueError):
            plan(doc)


if __name__ == "__main__":
    unittest.main()
