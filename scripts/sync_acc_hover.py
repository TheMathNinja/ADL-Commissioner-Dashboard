"""Mirror calculated Sal Adj breakdowns into native cell notes only."""
import json
import os
import re

SHEET = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw"
URL = "https://sheets.googleapis.com/v4/spreadsheets/" + SHEET
TABS = {"NFC Sal Adj", "AFC Sal Adj"}
# Recognize the original backfill too. Leave any accompanying manual text intact.
BLOCK = re.compile(
    r"^(?:Auto ACC · )?Original Y1: [^\n]+\nAccelerated Y2: [^\n]+\nTotal: \$[\d,.]+M(?=\n|$)"
)


def desired(cell):
    old = cell.get("note", "")
    text = cell.get("formattedValue", "")
    if "errorValue" in cell.get("effectiveValue", {}):
        raise ValueError("Calculation error in Sal Adj Notes")
    block = ""
    if text.startswith(("Original Y1:", "Auto ACC · Original Y1:")):
        block = re.sub(r"\s*\|\s*", "\n", text)
        if not BLOCK.fullmatch(block):
            raise ValueError("Unexpected ACC breakdown format")
    match = BLOCK.match(old)
    if match:
        tail = old[match.end():]
        if block:
            return block + tail
        return tail.removeprefix("\n\n")
    return block + ("\n\n" if block and old else "") + old


def plan(doc):
    requests = []
    tabs = doc["sheets"]
    if len(tabs) != 2 or {s["properties"]["title"] for s in tabs} != TABS:
        raise ValueError("Expected both Sal Adj tabs")
    for tab in tabs:
        grid, = tab["data"]
        rows = grid["rowData"]
        if (grid["startColumn"] != 17 or grid.get("startRow", 0) != 0
                or rows[0]["values"][0]["formattedValue"].strip().upper() != "NOTES"):
            raise ValueError("Expected NOTES in R1")
        for i, row in enumerate(rows[1:], 1):
            if not row.get("values"):
                continue
            cell = row["values"][0]
            note = desired(cell)
            if note != cell.get("note", ""):
                requests.append({"updateCells": {
                    "start": {"sheetId": tab["properties"]["sheetId"], "rowIndex": i, "columnIndex": 17},
                    "rows": [{"values": [{"note": note}]}], "fields": "note"}})
    return requests


def sync(session):
    def read():
        res = session.get(URL, params={
            "ranges": [f"'{tab}'!R1:R" for tab in sorted(TABS)],
            "fields": "sheets(properties(sheetId,title),data(startRow,startColumn,rowData(values(formattedValue,effectiveValue,note))))"
        }, timeout=30)
        res.raise_for_status()
        return res.json()

    doc = read()
    requests = plan(doc)
    if requests:
        if read() != doc:
            raise RuntimeError("Sheet changed during sync, deferring until next run")
        res = session.post(URL + ":batchUpdate", json={"requests": requests}, timeout=30)
        res.raise_for_status()
        if plan(read()):
            raise RuntimeError("ACC hover notes did not verify")
    print(f"Checked both Sal Adj tabs. Updated {len(requests)} ACC notes.")


if __name__ == "__main__":
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials
    credentials = Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"])
    sync(AuthorizedSession(credentials))
