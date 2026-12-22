"""Read-only snapshot reconciliation; stdout is included in the confirmation email."""
import csv
import io
import os
import sys
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


def money(value):
    return Decimal(value.strip().replace("$", "").replace(",", ""))


def column(n):
    return (column((n - 1) // 26) if n > 26 else "") + chr(65 + (n - 1) % 26)


# Same policy boundary as historical_fg_split_matches in check_saladj_reconciliation.R.
# Curator timestamps are local Eastern time. Never grandfather a new drop.
EQUAL_SPLIT_START = datetime(2026, 11, 26, 11, 30, 33)


def verified_split(year, team, ledger, entries, contracts, difference):
    """Explain the entire gap with unique historical drops and matching remaining charges."""
    rows = [r for r in entries if r[2] == team and r[7].strip()]
    balances = [money(r[7]) for r in rows]
    remaining = [money(r["amount"]) for r in ledger]
    if sum(balances) - sum(remaining) != difference:
        return False
    used = set()
    for item in contracts:
        if item["FRAN"] != team or item["FG"].lower() != "x":
            continue
        when = datetime.strptime(item["DATE"], "%m/%d/%Y %H:%M:%S")
        if (when.year != int(year) or when >= EQUAL_SPLIT_START or when.month < 7
                or any(item.get(k) for k in ("B/R", "TR/IB", "(S)", "JT", "ACC", "1.XX+", "RVSD?"))):
            continue
        salary, years = money(item["SALARY"]), int(item["YEARS"])
        if years < 2 or salary <= 0:
            continue
        first, last = item["PLAYER"].split(maxsplit=1)
        label = f"{first[0]}. {last}".casefold()
        day = f"{when.month}/{when.day}/{when.year}"
        short = f"{when.month}/{when.day}/{when.year % 100:02d}"
        matches = [i for i, r in enumerate(rows)
                   if r[1] == day and r[3].casefold() == label]
        drops = [r for r in ledger if r["description"].casefold().startswith(label + " - ")
                 and r["description"].casefold().split(" - ", 2)[1].endswith(f" dropped {short}")]
        if len(matches) != 1 or len(drops) != 1:
            continue
        i, drop = matches[0], drops[0]
        row = rows[i]
        if i in used:
            return False
        if (row[17].lower() != "x" or row[11].lower() != "x"
                or any(row[j] for j in (0, 9, 10, 12, 13, 14, 15, 18))
                or money(row[4]) != salary or int(row[5]) != years
                or row[6].strip() != item["CONTRACT"].strip()
                or money(drop["amount"]) != salary):
            continue
        # Guaranteed salaries escalate by 10% annually. Odd cents stay in year one.
        total = sum(salary * Decimal("1.10") ** n for n in range(years))
        cents = int((total * 100).to_integral_value(rounding=ROUND_HALF_UP))
        if (balances[i] * 100, money(row[8]) * 100) != ((cents + 1) // 2, cents // 2):
            continue
        used.add(i)
        balances[i] = salary
    return bool(used) and sorted(balances) == sorted(remaining)


def accepted_split(year, team, ledger, tab, difference):
    try:
        with Path(f"data/SalAdjCurator_{year}.csv").open(encoding="utf-8-sig") as f:
            contracts = list(csv.DictReader(f))
        # GViz blanks text headers on numeric columns in mixed-range reads.
        if sheet(tab, "H1:I1")[0] != [year + " PEN", str(int(year)+1) + " PEN"]:
            return False
        return verified_split(year, team, ledger, sheet(tab, "A2:S"), contracts, difference)
    except (OSError, ValueError, ArithmeticError, KeyError, IndexError, TypeError, csv.Error):
        return False


def sheet(tab, cells):
    key = os.getenv("CONTRACT_ADMIN_SHEET_ID", "1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw")
    query = urlencode(dict(tqx="out:csv", sheet=tab, range=cells, headers=0))
    with urlopen(f"https://docs.google.com/spreadsheets/d/{key}/gviz/tq?{query}", timeout=15) as r:
        return list(csv.reader(io.StringIO(r.read().decode("utf-8-sig"))))


def review(year, week):
    root = Path("data/cap_accounting") / year
    prefix = f"{year}w{week}_ADLsalary"
    def load(folder, name):
        with (root / folder / (prefix + name + ".csv")).open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    summary = load("summaries", "capsummary")
    teams = [row["FRANCHISE"] for row in summary]  # engine exports in MFL franchise-ID order
    ids = [r[0] for r in sheet("Cap Rollover", "A3:A34")]
    if len(set(teams)) != 32 or teams != ids:
        raise ValueError("Cap Rollover franchise list differs from snapshot")
    mfl = dict.fromkeys(teams, Decimal(0))
    archived = {team: [] for team in teams}
    for row in load("adjustment_snapshots", "adjustments"):
        i = int(row["franchise_id"])
        if not 1 <= i <= 32:
            raise ValueError("unexpected MFL franchise ID")
        mfl[teams[i-1]] += money(row["amount"])
        archived[teams[i-1]].append(row)
    admin = {}
    tabs = {}
    for conf in ("NFC", "AFC"):
        tab = conf + " Sal Adj"
        rows = sheet(tab, "U2:V17")
        if sheet(tab, "U1:V1") != [["FRAN", year + " ADJ"]] or len(rows) != 16:
            raise ValueError(conf + " adjustment totals unavailable")
        tabs.update((team, tab) for team, value in rows)
        admin.update((team, money(value)) for team, value in rows)
    start = 2 + 12 * (week - 1) + 8
    block = sheet("Cap Rollover", f"{column(start)}3:{column(start+2)}34")
    if set(admin) != set(teams) or len(block) != 32:
        raise ValueError("incomplete franchise coverage")
    issues = []
    for row, cells in zip(summary, block):
        team = row["FRANCHISE"]
        salary, adj = [money(row[f"W{week}_{field}"]) for field in ("RostSal", "Adj")]
        rs, ra = map(money, cells[:2])
        corr = money(cells[2]) if len(cells) > 2 and cells[2].strip() else Decimal(0)
        if rs != salary or ra != adj or mfl[team] != adj:
            issues.append(f"{team}: snapshot roster/ADJ ${salary:.2f}/${adj:.2f}; rollover ${rs:.2f}/${ra:.2f}; archived MFL ADJ ${mfl[team]:.2f}; Sal Adj tab ${admin[team]:.2f}. Verify source or repair writeback before changing CORR.")
        elif admin[team] != adj:
            if not corr and accepted_split(year, team, archived[team], tabs[team], admin[team] - adj):
                continue
            delta = admin[team] - adj
            issues.append(f"{team}: snapshot/MFL ADJ ${adj:.2f}; Sal Adj tab ${admin[team]:.2f}. Week {week} adjustment difference: {delta:+.2f}; existing CORR: {corr:+.2f}. " +
                          ("Already covered if this CORR is for these entries; do not add again." if corr == delta else
                           "If the sheet entries applied at capture, use this difference as CORR." if not corr else
                           "Check what existing CORR covers before combining adjustments."))
    return "\n".join(["Salary reconciliation: review needed" if issues else "Salary reconciliation: no actionable differences across 32 franchises.", *issues])


if __name__ == "__main__":
    print(review(sys.argv[1], int(sys.argv[2])))
