"""Mirror confirmed League Office iEXT filings into Contract Admin."""
import json
import os
import re
from email.utils import getaddresses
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


def plan_rows(grid, filing, order):
    offset = OFFSETS[filing["conference"]]
    keys = {team: index for index, team in enumerate(order)}
    team = filing["abbreviation"]
    if team not in keys:
        raise ValueError("Franchise is missing from Summary")
    rows = [[value(grid[row][offset + col], "userEnteredValue") for col in GREEN] for row in range(2, len(grid))]
    if any(row[1] not in keys for row in rows):
        raise ValueError("Unexpected franchise labels in EXT grid")
    if any(keys[a[1]] > keys[b[1]] for a, b in zip(rows, rows[1:])):
        raise ValueError("EXT franchise blocks are out of order")
    last, first = filing["player"].split(", ", 1)
    before, step = filing["before"], filing["step"]
    name = first[0] + ". " + last
    ranks = filing["sheetRanks"]
    new = [name, team, before["salary"], before["years"], step["years"] - before["years"],
           filing["sheetFifthYearOption"], filing["extensionWeek"], *ranks[0], *ranks[1], *ranks[2]]
    same = [index for index, row in enumerate(rows) if row[:7] == new[:7]]
    if len(same) > 1:
        raise ValueError("Duplicate existing rows for this extension")
    if same:
        return rows, rows, same[0] + 2
    matching = [index for index, row in enumerate(rows) if row[1] == team]
    if not matching:
        raise ValueError("Franchise has no EXT block")
    blanks = [index for index, row in enumerate(rows) if not row[0] and all(v is None for v in row[2:])]
    own = [index for index in blanks if index in matching]
    neighbor = [index for index in blanks if abs(keys[rows[index][1]] - keys[team]) == 1]
    if not own and not neighbor:
        raise ValueError("No green row is available in the franchise or adjacent blocks")
    blank = min(own or neighbor, key=lambda index: abs(index - matching[-1]))
    updated = [row for index, row in enumerate(rows) if index != blank]
    position = next((index for index, row in enumerate(updated)
                     if keys[row[1]] > keys[team] or
                     (row[1] == team and (not row[0] or row[6] > new[6]))), len(updated))
    updated.insert(position, new)
    return rows, updated, position + 2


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


def commissioner_recipients():
    from fafl_inactivity import MFL
    def addresses(raw):
        return [address for _, address in getaddresses([str(raw or "").replace(";", ",")]) if "@" in address]

    extras = addresses(os.getenv("ADL_ALERT_DIGEST_EXTRA_EMAILS"))
    fallback = addresses(os.getenv("ADL_ALERT_EMAIL_TO"))
    configured = os.getenv("ADL_ALERT_DIGEST_FRANCHISES") or "CHI,KCC,IND,SEA"
    franchises = {code.strip().upper() for code in configured.split(",")}
    try:
        source = MFL()
        source.host = "www46.myfantasyleague.com"
        source.login()
        rows = source.export("league", L="60206")["franchises"]["franchise"]
        recipients = [email for team in rows if team["abbrev"] in franchises
                      for email in addresses(team.get("email"))]
    except (OSError, ValueError, KeyError) as error:
        if not fallback:
            raise ValueError("MFL commissioner contacts unavailable and no fallback is configured") from error
        recipients = fallback
    return list(dict.fromkeys((recipients or fallback) + extras))


def alert(filing, reason):
    from send_plain_email import send_payload
    recipients = commissioner_recipients()
    if not recipients:
        raise ValueError("No commissioner recipients configured")
    send_payload({"to": recipients, "subject": f"ADL Contract Admin iEXT review · {filing['player']}",
                  "body": f"{filing['abbreviation']} · Week {filing['extensionWeek']}\n{reason}\n\n"
                          f"https://docs.google.com/spreadsheets/d/{SHEET}/edit#gid=354610340"})


def verify_terms(salary_cell, years_cell, expected, row):
    salary, years = value(salary_cell), value(years_cell)
    formulas = all("formulaValue" in entered(cell) for cell in (salary_cell, years_cell))
    if not formulas or salary != expected["salary"] or years != expected["years"]:
        raise ValueError(f"EXT row {row} calculates {salary!s} / {years!s} years. "
                         f"MFL confirmed {expected['salary']:.2f}M / {expected['years']} years.")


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

    def grid():
        doc = api("GET", params={"ranges": "EXT!A1:AY", "includeGridData": "true",
                                 "fields": "sheets(properties(sheetId),data(rowData(values(userEnteredValue,effectiveValue,effectiveFormat(backgroundColor,backgroundColorStyle)))))"})
        tab = doc["sheets"][0]
        return tab["properties"]["sheetId"], contract_grid(tab["data"][0]["rowData"])

    def mark(filing, state):
        return {"createDeveloperMetadata": {"developerMetadata": {"metadataKey": KEY,
            "metadataValue": filing["id"] + "|" + state, "location": {"spreadsheet": True}, "visibility": "DOCUMENT"}}}

    token = os.environ["ADL_OFFICE_LEDGER_READER"]
    with urlopen(Request(OFFICE, headers={"Authorization": "Bearer " + token, "User-Agent": "ADL-Commissioner-Dashboard/1.0", "Accept": "application/json"}), timeout=25) as response:
        filings = json.load(response)["filings"]
    _, current = grid()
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
        if ident + "|verified" in done or ident + "|alerted" in done:
            continue
        try:
            tab, cells = grid()
            offset = OFFSETS[filing["conference"]]
            old, new, row = plan_rows(cells, filing, order)
            batch(sheet_changes(cells, tab, offset, old, new))
            tab, cells = grid()
            salary_cell, years_cell = cells[row][offset + 23:offset + 25]
            verify_terms(salary_cell, years_cell, filing["step"], row + 1)
        except ValueError as error:
            alert(filing, str(error))
            batch([mark(filing, "alerted")])
        else:
            batch([mark(filing, "verified")])


if __name__ == "__main__":
    main()
