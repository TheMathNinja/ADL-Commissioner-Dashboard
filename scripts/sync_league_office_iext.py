"""Mirror confirmed League Office iEXT filings into Contract Admin."""
import json
import os
import re
import hashlib
from urllib.request import Request, urlopen

SHEET = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw"
BASE = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET}"
OFFICE = "https://adl-league-office.fili-mikey.workers.dev/api/iext-sheet-queue"
KEY = "adl_iext_filing"
GREEN = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 15, 16, 17)
OFFSETS = {"NFC": 0, "AFC": 26}


def entered(cell):
    return cell.get("userEnteredValue", {})


def value(cell, source="effectiveValue"):
    data = cell.get(source, {})
    return next(iter(data.values()), None)


def color(cell):
    fmt = cell.get("effectiveFormat", {})
    return fmt.get("backgroundColorStyle", {}).get("rgbColor", fmt.get("backgroundColor"))


def typed(item):
    if item is None:
        return {}
    return {"userEnteredValue": {"stringValue" if isinstance(item, str) else "numberValue": item}}


def contract_grid(row_data):
    """Keep sheet coordinates and stop before the first two empty rows after headers."""
    grid = []
    previous_blank = False
    for index, row in enumerate(row_data):
        cells = row.get("values", [])
        # Unused green slots still contain formulas, even when they display nothing.
        blank = index >= 2 and not any(
            entered(cell) or cell.get("effectiveValue") for cell in cells
        )
        if blank and previous_blank:
            return grid[:-1]
        if cells and str(value(cells[0]) or "").startswith("Visual Aid"):
            break
        grid.append((cells + [{}] * 51)[:51])
        previous_blank = blank
    raise ValueError("EXT is missing its two blank separator rows")


OWNER = "fili.mikey@gmail.com"
OVERFLOW = "iEXT-v1"
FORMULAS = tuple(i for i in range(25) if i not in GREEN)


class FullGrid(ValueError):
    pass


def row_ready(cells, offset, base):
    return (base and base.get("green", 0) > base.get("red", 0)
            and all(color(cells[offset+i]) == base and "formulaValue" not in entered(cells[offset+i])
                    for i in GREEN)
            and all("formulaValue" in entered(cells[offset+i]) for i in FORMULAS))


def plan_rows(grid, filing, order, *, checked=False):
    offset = OFFSETS[filing["conference"]]
    keys = {team: index for index, team in enumerate(order)}
    team = filing["abbreviation"]
    if team not in keys:
        raise ValueError("Franchise is missing from Summary")
    rows = [[value(grid[row][offset + col], "userEnteredValue") for col in GREEN] for row in range(2, len(grid))]
    if any(row[1] not in keys for row in rows):
        raise ValueError("Unexpected franchise labels in EXT grid")
    last, first = filing["player"].split(", ", 1)
    before, step = filing["before"], filing["step"]
    name = first[0] + ". " + last
    ranks = filing["sheetRanks"]
    new = [name, team, before["salary"], before["years"], step["years"] - before["years"],
           filing["sheetFifthYearOption"], filing["extensionWeek"], *ranks[0], *ranks[1], *ranks[2]]
    if len(ranks) != 3 or not all(len(r) == 3 for r in ranks):
        raise ValueError("Malformed extension ranks")
    same = [index for index, row in enumerate(rows) if row[:7] == new[:7]]
    if len(same) > 1:
        raise ValueError("Duplicate existing rows for this extension")
    if same:
        return rows, rows, same[0] + 2
    if any(r[:2] == new[:2] for r in rows):
        raise ValueError("Existing franchise and player match with different terms")
    matching = [i for i, r in enumerate(rows) if r[1] == team]
    if not matching:
        raise ValueError("Franchise has no EXT block")
    # Allocate a logical slot before ordering the green inputs by Summary.
    blanks = [i for i, r in enumerate(rows) if r[0] is None and all(v is None for v in r[2:])]
    if not blanks:
        raise FullGrid("All existing contract slots are occupied")
    if checked:
        base = color(grid[2][offset])
        blanks = [i for i in blanks if row_ready(grid[i+2], offset, base)
                  and all(not entered(grid[i+2][offset+j]) and not grid[i+2][offset+j].get("effectiveValue")
                          for j in GREEN if j != 1)]
        if not blanks:
            raise ValueError("No formula-ready green slot could be verified")
    def priority(i):
        donor = rows[i][1]
        # Keep at least one row per franchise; prefer teams with extra space.
        distance = min(abs(i-j) for j in matching)
        capacity = sum(rows[j][1] == donor for j in blanks)
        return (donor != team, capacity < 2, distance > 1, capacity < 4, distance, i)
    usable = [i for i in blanks if rows[i][1] == team or sum(r[1] == rows[i][1] for r in rows) > 1]
    if not usable:
        raise FullGrid("Only reserved franchise slots remain")
    blank = min(usable, key=priority)
    updated = rows.copy()
    updated[blank] = new
    return rows, updated, blank + 2


def sheet_changes(grid, tab, offset, original, updated):
    requests = []
    base_green = color(grid[2][offset])
    if not base_green or base_green.get("green", 0) <= base_green.get("red", 0):
        raise ValueError("EXT input fill color could not be verified")
    for index, (old, new) in enumerate(zip(original, updated), 2):
        for column, previous, item in zip(GREEN, old, new):
            if previous == item:
                continue
            target = grid[index][offset + column]
            if "formulaValue" in entered(target) or color(target) != base_green:
                raise ValueError("Requested change falls outside the green inputs")
            requests.append({"updateCells": {"start": {"sheetId": tab, "rowIndex": index,
                             "columnIndex": offset + column}, "rows": [{"values": [typed(item)]}],
                             "fields": "userEnteredValue"}})
    return requests


def ordered_changes(grid, positions, tab, offset, old, planned, row, order):
    """Order logical slots, leaving all physical formulas and the other conference fixed."""
    if len(order) != len(set(order)) or len(positions) != len(grid):
        raise ValueError("Invalid franchise order or EXT mapping")
    keys = {team: i for i, team in enumerate(order)}
    # Preserve the order of earlier filings, including when a borrowed
    # green slot precedes the franchise's own block.
    sources = sorted(range(len(planned)), key=lambda i: (
        keys[planned[i][1]], i == row-2 and old[i][1] != planned[i][1]))
    updated = [planned[i] for i in sources]
    base = color(grid[2][offset])
    changes = sheet_changes(grid, tab, offset, old, updated)
    for change in changes:
        start = change["updateCells"]["start"]
        start["rowIndex"] = positions[start["rowIndex"]]
    def template(i):
        if not row_ready(grid[i], offset, base):
            raise ValueError("Cannot move a contract through an unverified template")
        # Normalize only relative references to this physical row.
        pattern = rf"\b([A-Z]{{1,3}}){positions[i]+1}\b"
        return [re.sub(pattern, r"\1@", entered(grid[i][offset+j])["formulaValue"])
                for j in FORMULAS]
    for target, source in enumerate(sources, 2):
        source += 2
        if source == target:
            continue
        if template(target) != template(source):
            raise ValueError("EXT formulas differ between franchise slots")
        for j in range(25):
            note = grid[source][offset+j].get("note", "")
            if note != grid[target][offset+j].get("note", ""):
                changes.append({"updateCells": {
                    "start": dict(sheetId=tab, rowIndex=positions[target], columnIndex=offset+j),
                    "rows": [{"values": [{"note": note}]}], "fields": "note"}})
    return updated, sources.index(row-2)+2, sources, changes


def verify_order(before, after, offset, updated, sources, row):
    for i, source in enumerate(sources, 2):
        if [value(after[i][offset+j], "userEnteredValue") for j in GREEN] != updated[i-2]:
            raise ValueError("Contract inputs did not match on readback")
        for j in FORMULAS:
            if entered(after[i][offset+j]) != entered(before[i][offset+j]):
                raise ValueError("Contract formulas changed during sync")
            if i != row and value(after[i][offset+j]) != value(before[source+2][offset+j]):
                raise ValueError("Existing extension calculation changed")
        if any(after[i][offset+j].get("note", "") != before[source+2][offset+j].get("note", "")
               for j in range(25)):
            raise ValueError("Contract note did not follow its entry")


def conference_grid(raw, offset):
    grid = contract_grid(raw)
    positions = list(range(len(grid)))
    # Keep both separator rows and every lookup address fixed, including external readers.
    for i, row in enumerate(raw[len(grid)+2:], len(grid)+2):
        cells = (row.get("values", []) + [{}]*51)[:51]
        if value(cells[25], "userEnteredValue") == OVERFLOW and entered(cells[offset+1]):
            grid.append(cells)
            positions.append(i)
    return grid, positions


def append_slot(tab, size, grid, offset, team):
    # Grow only at the physical end. Never insert above the salary lookup table.
    if tab != 354610340 or size < len(grid) + 2 or size >= 10000:
        raise ValueError("Unrecognized EXT sheet or capacity")
    base = color(grid[2][offset])
    source = next((i for i in range(2, len(grid)) if
                   value(grid[i][offset+1], "userEnteredValue") == team
                   and row_ready(grid[i], offset, base)), None)
    if source is None:
        raise ValueError("No verified franchise template")
    requests = [{"appendDimension": {"sheetId": tab, "dimension": "ROWS", "length": 1}}]
    def region(row, start, end):
        return dict(sheetId=tab, startRowIndex=row, endRowIndex=row+1,
                    startColumnIndex=offset+start, endColumnIndex=offset+end)
    for paste, start, end in [("PASTE_FORMAT",0,25), ("PASTE_DATA_VALIDATION",0,25),
                               ("PASTE_FORMULA",10,11), ("PASTE_FORMULA",14,15),
                               ("PASTE_FORMULA",18,25)]:
        requests.append({"copyPaste":dict(source=region(source,start,end),
                         destination=region(size,start,end), pasteType=paste)})
    for col, item in ((25, OVERFLOW), (offset+1, team)):
        requests.append({"updateCells": {"start": dict(sheetId=tab,rowIndex=size,columnIndex=col),
                         "rows":[{"values":[typed(item)]}], "fields":"userEnteredValue"}})
    return requests


def alert(filing, reason):
    from send_plain_email import send_payload
    send_payload({"to": [OWNER], "subject": f"ADL Contract Admin iEXT review · {filing['player']}",
                  "body": f"{filing['abbreviation']} · Week {filing['extensionWeek']}\n{reason}\n\n"
                          f"https://docs.google.com/spreadsheets/d/{SHEET}/edit#gid=354610340"})


def verify_terms(salary_cell, years_cell, expected, row):
    salary, years = value(salary_cell), value(years_cell)
    formulas = all("formulaValue" in entered(cell) for cell in (salary_cell, years_cell))
    if not formulas or salary != expected["salary"] or years != expected["years"]:
        raise ValueError(f"EXT row {row} calculates {salary!s} / {years!s} years. "
                         f"MFL confirmed {expected['salary']:.2f}M / {expected['years']} years.")


def capacity_retry(filing):
    # Only the three confirmed 2026 W16 capacity alerts. Never replay other reviews.
    key = f"{filing['abbreviation']}|{filing['extensionWeek']}|{filing['player']}"
    return filing["conference"] == "AFC" and hashlib.sha256(key.encode()).hexdigest() in {
        "85491c2bcd706ebf358c698b9c7b2b2662a5556eebd7ae952013b7fdce08caaa",
        "bfeca801dc3c8bbfbd0c8a0eb458db2bd41a174cfc088c7f2cd2dbc3826fb33c",
        "21fbb11245e7204925ea4e65d3047198f52cebfa69ec0f88aa6569ca6261ecb6",
    }


def main():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials
    credentials = Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"])
    google = AuthorizedSession(credentials)

    def api(method, resource="", **kwargs):
        response = google.request(method, BASE + resource, timeout=25, **kwargs)
        response.raise_for_status()
        return response.json()

    def batch(requests):
        if requests:
            api("POST", ":batchUpdate", json={"requests": requests})

    def grid(offset=0):
        doc = api("GET", params={"ranges": "EXT!A1:AY", "includeGridData": "true",
                                 "fields": "sheets(properties(sheetId,gridProperties(rowCount)),data(rowData(values(note,userEnteredValue,effectiveValue,effectiveFormat(backgroundColor,backgroundColorStyle)))))"})
        tab = doc["sheets"][0]
        props = tab["properties"]
        raw = tab["data"][0]["rowData"]
        return props["sheetId"], props["gridProperties"]["rowCount"], *conference_grid(raw, offset)

    def mark(filing, state):
        return {"createDeveloperMetadata": {"developerMetadata": {"metadataKey": KEY,
            "metadataValue": filing["id"] + "|" + state, "location": {"spreadsheet": True}, "visibility": "DOCUMENT"}}}

    token = os.environ["ADL_OFFICE_LEDGER_READER"]
    with urlopen(Request(OFFICE, headers={"Authorization": "Bearer " + token, "User-Agent": "ADL-Commissioner-Dashboard/1.0", "Accept": "application/json"}), timeout=25) as response:
        filings = json.load(response)["filings"]
    _, _, current, _ = grid()
    print(f"EXT last contract row: {len(current)}")
    if not filings:
        return
    lookup = {"dataFilters": [{"developerMetadataLookup": {"metadataKey": KEY}}]}
    found = api("POST", "/developerMetadata:search", json=lookup).get("matchedDeveloperMetadata", [])
    done = {row["developerMetadata"]["metadataValue"] for row in found}
    summary = api("GET", "/values/Summary!A2:A34")["values"]
    order = [row[0] for row in summary if row]
    for filing in filings:
        ident = filing["id"]
        if ident + "|verified" in done or ident + "|review-v2" in done:
            continue
        if ident + "|alerted" in done and not capacity_retry(filing):
            continue
        try:
            offset = OFFSETS[filing["conference"]]
            tab, size, cells, positions = grid(offset)
            try:
                old, new, row = plan_rows(cells, filing, order, checked=True)
            except FullGrid:
                if grid(offset) != (tab, size, cells, positions):
                    raise RuntimeError("EXT changed before expansion; retry on the next sync")
                batch(append_slot(tab, size, cells, offset, filing["abbreviation"]))
                tab, size, cells, positions = grid(offset)
                old, new, row = plan_rows(cells, filing, order, checked=True)
            new, row, sources, changes = ordered_changes(
                cells, positions, tab, offset, old, new, row, order)
            physical = positions[row]
            if changes:
                tab2, size2, latest, mapping = grid(offset)
                if (tab2, size2, mapping, latest) != (tab, size, positions, cells):
                    raise RuntimeError("EXT changed during planning; retry on the next sync")
                batch(changes)
            tab2, size2, saved_grid, mapping = grid(offset)
            if (tab2, size2, mapping) != (tab, size, positions):
                raise ValueError("Contract grid changed during sync")
            verify_order(cells, saved_grid, offset, new, sources, row)
            saved = saved_grid[row]
            verify_terms(*saved[offset+23:offset+25], filing["step"], physical+1)
        except ValueError as error:
            alert(filing, str(error))
            batch([mark(filing, "review-v2")])
        else:
            batch([mark(filing, "verified")])


if __name__ == "__main__":
    main()
