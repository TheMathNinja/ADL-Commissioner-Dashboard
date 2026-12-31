"""Read ADL Contract Admin and MFL. Publish league aggregates only."""

import argparse
import json
import os
import re
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from mfl_budget import guarded_open
from nfl_teams import MFL_TEAMS, mfl_team

ET = ZoneInfo("America/Toronto")
BASE = Path(__file__).resolve().parents[1]
SNAPSHOT = BASE / "data/nfl_contracts/adl.json"
ADMIN = "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets/"
TABS = ("Summary", "FT Auc", "NFC RFA", "AFC RFA")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cell(row, index):
    value = str(row[index]).strip() if index < len(row) else ""
    require(not value.startswith("#"), "Spreadsheet formula error in decision data")
    return value


def team(raw):
    code = mfl_team(raw, strict=True)
    require(code in MFL_TEAMS, "Expected an ADL franchise")
    return code


def read_contracts(tabs):
    """Count team/player filings. Different conferences can own the same player."""
    decisions = defaultdict(set)
    summary = tabs["Summary"]
    headers = [str(h).strip().upper() for h in summary[0]]
    require(
        "FT" in headers
        and "5YO" in headers
        and any(h.startswith("ERFA") for h in headers),
        "Summary layout changed",
    )
    teams = set()
    tags = {}
    for row in summary[1:]:
        if cell(row, 0) in ("", "Club"):
            continue
        club = team(cell(row, 0))
        require(club not in teams, "Duplicate Summary franchise")
        teams.add(club)
        for i, label in enumerate(headers):
            val = cell(row, i)
            if not val:
                continue
            tag = re.search(r"\(([A-Za-z0-9/]+)\)$", val)
            code = tag[1].upper() if tag else ""
            player = re.sub(r"\s*\([^()]+\)$", "", val).strip().casefold()
            if label.startswith("ERFA") or (label.startswith("RFA") and code == "ERFA"):
                require(
                    player and not re.search(r"forfeit|unused|^[-0-9]+$", player),
                    "Check ERFA slot notation",
                )
                decisions["erfa_signed"].add((club, player))
            elif label == "5YO":
                decisions["option"].add((club, player))
            elif label == "FT":
                require(code in ("EFT", "NEFT", "TT"), "Review FT marker")
                tags[club] = code
            elif code == "MEXT":
                decisions["market_designations"].add((club, player))
    require(teams == MFL_TEAMS, "Expected all 32 ADL franchises")
    # Earlier exclusive tags skipped the auction. Some later tags appear only
    # in FT Auc. One tag per club, with a transition tag distinct from an FT.
    ft = tabs["FT Auc"]
    col = ft[0].index("TAG")
    for row in ft[1:]:
        if not cell(row, 0) or cell(row, 1) == "FRAN":
            continue
        club = team(cell(row, 1))
        code = cell(row, col).upper()
        require(
            code in ("EFT", "NEFT", "TT") and tags.get(club, code) == code,
            "Conflicting tag classifications",
        )
        tags[club] = code
    decisions["franchise"] = {
        (club, code) for club, code in tags.items() if code != "TT"
    }
    decisions["erfa_tender"] = decisions["erfa_signed"].copy()
    for tab in ("NFC RFA", "AFC RFA"):
        rows = tabs[tab]
        require(rows[0][:3] == ["TENDERED PLAYER", "FRAN", "TAG"], "RFA layout changed")
        winner = rows[0].index("HIGH BIDDER")
        outcome = rows[0].index("DECISION")
        for row in rows[1:]:
            if not cell(row, 0):
                continue
            club = team(cell(row, 1))
            key = (club, cell(row, 0).casefold())
            require(
                re.fullmatch(r"(?:[FSR]RFA|ORFA[1-7N]?)", cell(row, 2).upper()),
                "Unknown RFA tag",
            )
            decisions["rfa_tender"].add(key)
            # ADL has no separate NFL tender signature. Compare only uncontested
            # returns, keeping contested retentions and transfers out of this proxy.
            if cell(row, outcome).startswith("Retain") and cell(row, winner) == club:
                decisions["rfa_signed"].add(key)
    for tab in ["EXT"] if "EXT" in tabs else ["oEXT", "iEXT"]:
        rows = tabs[tab]
        for conference in ("NFC", "AFC"):
            i = rows[0].index(conference + " PLAYER")
            require(
                rows[0][i + 4] == "EXT YRS" and rows[0][i + 6] == "WEEK",
                "Extension layout changed",
            )
            in_footer = False
            for r in rows[2:]:
                if not in_footer and cell(r, 0).startswith("Visual Aid"):
                    in_footer = True
                if in_footer and (tab != "EXT" or len(r) <= 25 or r[25] != "iEXT-v1"):
                    continue
                if not cell(r, i):
                    continue
                require(
                    cell(r, i + 4).isdigit()
                    and int(cell(r, i + 4)) > 0
                    and cell(r, i + 6).isdigit(),
                    "Incomplete extension",
                )
                key = (team(cell(r, i + 1)), cell(r, i).casefold())
                decisions["extension"].add(key)
                decisions["inseason" if int(cell(r, i + 6)) else "offseason"].add(key)
    return decisions


def future_wins(payload, year):
    # First spring auction, with $0 to $100,000 bids in $1,000 increments.
    # The next auction uses ordinary contract prices and is separately dated.
    rows = payload["transactions"]["transaction"]
    if isinstance(rows, dict):
        rows = [rows]
    wins = []
    for r in rows:
        if r["type"] != "AUCTION_WON":
            continue
        day = datetime.fromtimestamp(int(r["timestamp"]), ET)
        if day.year == year and day.month in (3, 4):
            wins.append((day, r))
    if not wins:
        return set()
    first = min(day for day, _ in wins)
    awards = set()
    for day, r in wins:
        player, amount, *_ = r["transaction"].split("|")
        valid = amount.isdigit() and int(amount) <= 100000 and int(amount) % 1000 == 0
        if day - first > timedelta(hours=96):
            require(
                not valid, "Unexpected additional R/F price outside the opening auction"
            )
            continue
        require(
            valid and player.isdigit() and 1 <= int(r["franchise"]) <= 32,
            "Unexpected opening auction format",
        )
        awards.add((r["franchise"], player))
    return awards


def aggregate(tabs, transactions, year, checked):
    groups = read_contracts(tabs)
    groups["future"] = future_wins(transactions, year)
    if checked >= date(year, 5, 1):
        require(groups["future"], "Missing spring auction results")
    result = {}
    for kind in (
        "erfa_signed",
        "erfa_tender",
        "future",
        "franchise",
        "rfa_tender",
        "rfa_signed",
        "extension",
        "option",
        "market_designations",
        "inseason",
        "offseason",
    ):
        items = groups[kind]
        if items:
            result[kind] = [len(items), len({t for t, _ in items})]
    return {"checked": checked.isoformat(), "counts": result}


def google_reader():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials

    return AuthorizedSession(
        Credentials.from_service_account_info(
            json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]),
            scopes=[
                "https://www.googleapis.com/auth/spreadsheets.readonly",
                "https://www.googleapis.com/auth/drive.metadata.readonly",
            ],
        )
    )


def api(session, url, **params):
    resp = session.get(url, params=params, timeout=40)
    require(resp.status_code == 200, f"Contract Admin read failed ({resp.status_code})")
    return resp.json()


def find_book(session, year):
    if year == 2026:
        return ADMIN
    title = f"{year} ADL Contract Admin"
    files = api(
        session,
        "https://www.googleapis.com/drive/v3/files",
        q=f"name = '{title}' and trashed = false and mimeType = 'application/vnd.google-apps.spreadsheet'",
        fields="files(id)",
        supportsAllDrives="true",
        includeItemsFromAllDrives="true",
    )["files"]
    require(len(files) <= 1, "Multiple annual Contract Admin files")
    return files[0]["id"] if files else None


def read_book(session, book, year):
    base = SHEETS + book
    meta = api(session, base, fields="properties(title),sheets(properties(title))")
    require(
        meta["properties"]["title"] == f"{year} ADL Contract Admin",
        "Wrong Contract Admin season",
    )
    available = {s["properties"]["title"] for s in meta["sheets"]}
    names = list(TABS) + (["EXT"] if "EXT" in available else ["oEXT", "iEXT"])
    response = api(
        session, base + "/values:batchGet", ranges=[f"'{n}'!A:BF" for n in names]
    )
    return {n: r["values"] for n, r in zip(names, response["valueRanges"], strict=True)}


def mfl_transactions(year):
    def get(base, kind):
        url = f"{base}/{year}/export?TYPE={kind}&L=60206&JSON=1"
        with guarded_open(urllib.request.urlopen, url, timeout=60) as f:
            data = json.load(f)
        require("error" not in data, "MFL export unavailable")
        return data

    league = get("https://api.myfantasyleague.com", "league")["league"]
    require(
        str(league["id"]) == "60206"
        and "Analytics Dynasty" in league["name"]
        and re.fullmatch(r"https://www\d+\.myfantasyleague\.com", league["baseURL"]),
        "Wrong ADL league",
    )
    return get(league["baseURL"], "transactions")


def refresh(folder=None):
    today = datetime.now(ET).date()
    snapshots = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else {}
    session = None if folder else google_reader()
    # Before rollover, finalize the prior season. New workbooks are discovered
    # by exact title, never inferred from the previous book's column labels.
    first = 2021 if folder else today.year - int(today.month <= 3)
    for year in range(first, today.year + 1):
        if folder:
            tabs = json.loads((folder / f"{year}-admin.json").read_text())
            transactions = json.loads(
                (folder / f"{year}-transactions.json").read_text()
            )
        else:
            book = find_book(session, year)
            if not book and year == today.year and today.month <= 3:
                print("Awaiting new ADL workbook")
                continue
            require(book, "Annual ADL Contract Admin workbook unavailable")
            tabs = read_book(session, book, year)
            transactions = mfl_transactions(year)
        snapshot = aggregate(tabs, transactions, year, today)
        prior = snapshots.get(str(year), {}).get("counts", {})
        for kind, (previous, _) in prior.items():
            current = snapshot["counts"].get(kind, [0])[0]
            require(
                current and current >= previous * 0.85,
                f"Check ADL {year} {kind} decrease",
            )
        snapshots[str(year)] = snapshot
        print(year, snapshot["counts"])
    SNAPSHOT.write_text(json.dumps(snapshots, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--archive",
        type=Path,
        help="Private annual Sheets values and MFL transaction JSON",
    )
    refresh(parser.parse_args().archive)
