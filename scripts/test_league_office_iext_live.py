"""Exercise the production sheet writer on a disposable worksheet and send a labeled test alert."""
import json
import os
from urllib.request import urlopen

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

import sync_league_office_iext as job

FILING = {"id":"rehearsal", "conference":"NFC", "abbreviation":"SEA", "player":"Elliss, Christian",
          "before":{"salary":1.1,"years":1}, "step":{"salary":3.29,"years":3}, "extensionWeek":12,
          "sheetRanks":[["LB",30,33],["LB",30,33],["LB",60,59]], "sheetFifthYearOption":None}


def main():
    auth = Credentials.from_service_account_info(json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]),
                                                scopes=["https://www.googleapis.com/auth/spreadsheets"])
    session = AuthorizedSession(auth)

    def api(method, route="", **kwargs):
        response = session.request(method, job.BASE + route, timeout=25, **kwargs)
        response.raise_for_status()
        return response.json()

    def batch(requests):
        return api("POST", ":batchUpdate", json={"requests": requests})

    def grid(name):
        result = api("GET", params={"ranges": f"'{name}'!A1:AY83", "includeGridData": "true",
                     "fields": "sheets(properties(sheetId),data(rowData(values(userEnteredValue,effectiveValue,effectiveFormat(backgroundColor,backgroundColorStyle)))))"})
        values = result["sheets"][0]["data"][0]["rowData"]
        return [(r.get("values", []) + [{}] * 51)[:51] for r in values]

    def formulas(cells):
        return {(r,c):job.entered(cell)["formulaValue"] for r,row in enumerate(cells)
                for c,cell in enumerate(row) if "formulaValue" in job.entered(cell)}

    def mfl():
        with urlopen("https://www46.myfantasyleague.com/2026/export?L=60206&JSON=1&TYPE=rosters",timeout=25) as response:
            teams = json.load(response)["rosters"]["franchise"]
        return next(p for t in teams if t["id"]=="0016" for p in t["player"] if p["id"]=="15681")

    initial_mfl = mfl()
    live = grid("EXT")
    metadata = api("GET", params={"fields":"sheets(properties(sheetId,title)" + ")"})
    original_id = next(x["properties"]["sheetId"] for x in metadata["sheets"] if x["properties"]["title"]=="EXT")
    name = "iEXT rehearsal " + os.environ["GITHUB_RUN_ID"]
    copied = batch([{"duplicateSheet":{"sourceSheetId":original_id,"newSheetName":name}}])
    sheet_id = copied["replies"][0]["duplicateSheet"]["properties"]["sheetId"]
    try:
        cells = grid(name)
        green_row = next(i for i, row in enumerate(cells) if job.value(row[0])=="C. Elliss" and job.value(row[1])=="SEA")
        before_formulas = formulas(cells)
        # Clear only the writer's verified green inputs in the disposable copy.
        for col in job.GREEN:
            assert "formulaValue" not in job.entered(cells[green_row][col])
            assert job.color(cells[green_row][col]) == job.color(cells[2][0])
        batch([{"updateCells":{"start":{"sheetId":sheet_id,"rowIndex":green_row,"columnIndex":c},
                               "rows":[{"values":[{}]}],"fields":"userEnteredValue"}} for c in job.GREEN if c!=1])
        cells = grid(name)
        order = [x[0] for x in api("GET","/values/Summary!A2:A34")["values"] if x]
        old,new,row = job.plan_rows(cells,FILING,order)
        writes = job.sheet_changes(cells,sheet_id,0,old,new)
        assert writes and all(w["updateCells"]["start"]["columnIndex"] in job.GREEN for w in writes)
        batch(writes)
        current = grid(name)
        assert formulas(current)==before_formulas, "Blue formulas changed"
        salary, years = (job.value(c) for c in current[row][23:25])
        assert (salary,years)==(float(initial_mfl["salary"]),int(initial_mfl["contractYear"]))
        print("Real Sheets write changed green cells only; blue formulas match MFL.")
        job.verify_terms(*current[row][23:25], FILING["step"], row + 1)
        try:
            job.verify_terms(*current[row][23:25], {"salary": round(salary + .01, 2), "years": years}, row + 1)
        except ValueError as error:
            job.alert(dict(FILING,player="[TEST] Elliss, Christian"),
                      "SIMULATED MISMATCH — no live contracts changed. " + str(error))
        else:
            raise AssertionError("The mismatch was not detected")
        print("Commissioner SMTP accepted the labeled simulated mismatch email.")
    finally:
        batch([{"deleteSheet":{"sheetId":sheet_id}}])
    assert mfl()==initial_mfl
    assert [[job.entered(c) for c in row] for row in grid("EXT")]==[[job.entered(c) for c in row] for row in live]
    print("Temporary sheet removed; original formulas and live MFL contract verified unchanged.")


if __name__=="__main__":
    main()
