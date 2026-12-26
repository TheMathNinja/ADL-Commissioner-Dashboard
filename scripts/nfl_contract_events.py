"""Monthly, read-only NFL research. The published database is also the next run's input."""

import argparse
import csv
import gzip
import io
import json
import re
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

import nfl_contract_reports as reports
from bs4 import BeautifulSoup
from nfl_teams import MFL_TEAMS, mfl_team

ROOT = Path(__file__).resolve().parents[1]
SITES = json.loads((ROOT / "config/nfl_club_sites.json").read_text())
RELEASE = "https://github.com/nflverse/nflverse-data/releases/download/"
ARCHIVE = ROOT / "docs/downloads/nfl-contracts.sqlite.gz"
PAGE = ROOT / "docs/nfl-contracts.html"
LABELS = {
    "erfa_signed": "ERFA signings",
    "future": "Reserve/future signings",
    "erfa_tender": "ERFA tenders",
    "franchise": "Franchise tags",
    "rfa_tender": "RFA tenders",
    "extension": "Extensions",
    "option": "Fifth-year options exercised",
    "option_declined": "Fifth-year options declined",
    "rfa_signed": "RFA tender signings",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
 id TEXT PRIMARY KEY, provider TEXT, year INTEGER, team TEXT,
 url TEXT, checked TEXT, status TEXT, input_rows INTEGER);
CREATE TABLE IF NOT EXISTS evidence(
 source TEXT REFERENCES sources(id), day TEXT, team TEXT, kind TEXT,
 player TEXT, person TEXT, esb TEXT, gsis TEXT, detail TEXT, raw_team TEXT, ref TEXT,
 UNIQUE(source,day,team,kind,player,detail,ref));
CREATE TABLE IF NOT EXISTS review(
 source TEXT REFERENCES sources(id), day TEXT, reason TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS candidates(
 source TEXT REFERENCES sources(id), day TEXT, team TEXT, player TEXT, person TEXT,
 detail TEXT, PRIMARY KEY(source,day,team,person));
CREATE TABLE IF NOT EXISTS withdrawals(
 year INTEGER, team TEXT, person TEXT, reported TEXT, url TEXT,
 PRIMARY KEY(year, team, person));
CREATE VIEW IF NOT EXISTS erfa_audit AS
 WITH counts AS (
   SELECT CAST(substr(day,1,4) AS INTEGER) AS year,team,person,coalesce(max(CASE WHEN source LIKE 'verse:%' THEN player END),min(CASE WHEN kind='erfa_signed' THEN player END),min(player)) AS player,
     max(kind='erfa_signed') AS signed,
     max(kind='erfa_tender') AS tender,
     max(kind='erfa_signed' AND (source LIKE 'verse:%' OR source='scrape')) AS league,
     max(kind='erfa_signed' AND ref!='paired') AS direct,
     group_concat(DISTINCT CASE WHEN kind='erfa_tender' THEN source END) AS tender_sources
   FROM evidence WHERE kind IN ('erfa_signed','erfa_tender') AND day>='2021'
   GROUP BY substr(day,1,4),team,person
 )
 SELECT counts.*, CASE WHEN league THEN 'league' WHEN direct THEN 'supplement'
   WHEN signed THEN 'matched' WHEN w.url IS NOT NULL THEN 'withdrawn'
   ELSE 'unresolved' END AS basis, w.url AS withdrawal_url
 FROM counts LEFT JOIN withdrawals w USING(year,team,person);
CREATE VIEW IF NOT EXISTS events AS
 SELECT CAST(substr(day,1,4) AS INTEGER) AS year,team,kind,person,
 coalesce(max(CASE WHEN source LIKE 'verse:%' THEN player END),min(player)) AS player,
 min(day) AS first_report, max(day) AS last_report, max(esb) AS esb, max(gsis) AS gsis,
 group_concat(DISTINCT source) AS sources
 FROM evidence GROUP BY substr(day,1,4),team,kind,person;
CREATE VIEW IF NOT EXISTS annual AS
 SELECT year,kind,count(*) AS observed,count(distinct team) AS teams
 FROM events GROUP BY year,kind;
CREATE VIEW IF NOT EXISTS team_year AS
 SELECT year,team,kind,count(*) AS observed FROM events GROUP BY year,team,kind;
"""


def key(name):
    name = re.sub(r"(?i)[, ]+\b(jr|sr|ii|iii|iv|v)\.?$", "", name.strip())
    return re.sub("[^a-z]", "", unicodedata.normalize("NFKD", name).lower())


def fetch(url, cache, file):
    if cache:
        return (cache / file).read_bytes()
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "ADL-Commissioner-Dashboard/1.0 (monthly NFL research)"
                },
            )
            with urllib.request.urlopen(req, timeout=35) as response:
                return response.read()
        except OSError as e:
            if attempt == 2 or (
                isinstance(e, urllib.error.HTTPError) and e.code in (403, 404)
            ):
                raise
            time.sleep(3 * (attempt + 1))


def begin(db, sid, provider, year, team, url, checked, n):
    old = db.execute("SELECT input_rows FROM sources WHERE id=?", (sid,)).fetchone()
    if not n or (old and n < old[0] * 0.9):
        raise ValueError(f"Unexpected source size for {sid}: {n}")
    db.execute("DELETE FROM evidence WHERE source=?", (sid,))
    db.execute("DELETE FROM candidates WHERE source=?", (sid,))
    db.execute("DELETE FROM review WHERE source=?", (sid,))
    db.execute(
        "INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?,?,?,?)",
        (sid, provider, year, team, url, checked, "read", n),
    )


def add(db, sid, day, team, kind, name, detail, raw="", ref="", esb="", gsis=""):
    date.fromisoformat(day)
    if team not in MFL_TEAMS or not key(name) or kind not in LABELS:
        raise ValueError((team, name, kind))
    # Verified changes of name / club spellings. The raw wording remains in detail.
    if kind in ("erfa_signed", "erfa_tender"):
        if (day[:4], team, name) == ("2021", "MIA", "Jamal Perry"):
            name = "Jomal Wiltz"
        if (day[:4], team, name) == ("2026", "NYJ", "Marcelino McCrary-Bal"):
            name = "Marcelino McCrary-Ball"
    db.execute(
        "INSERT OR IGNORE INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (sid, day, team, kind, name, key(name), esb, gsis, detail, raw, ref),
    )


def verse(db, year, checked, cache):
    sid = f"verse:{year}"
    url = RELEASE + f"transactions/transactions_{year}.csv"
    rows = list(
        csv.DictReader(
            io.StringIO(fetch(url, cache, f"{year}.csv").decode("utf-8-sig"))
        )
    )
    begin(db, sid, "nflverse", year, "", url, checked, len(rows))
    for r in rows:
        if int(r["season"]) != year:
            raise ValueError("Wrong season")
        if r["transaction_code"] == "FA03":
            if r["description"] != "Exclusive Rights Signing":
                raise ValueError("FA03 changed")
            add(
                db,
                sid,
                r["date"],
                mfl_team(r["to_team"], strict=True),
                "erfa_signed",
                r["full_name"],
                r["description"],
                r["to_team"],
                "FA03",
                r["esb_id"],
                r["gsis_id"],
            )


def original(db, path, checked):
    # Resolve old and current NFL.com nicknames using unambiguous date + player
    # matches to nflverse. Keep the source nickname and row ID for audits.
    if path.suffix.lower() == ".rds":
        import pyreadr

        data = pyreadr.read_r(str(path))[None]
        rows = data.loc[data.transaction_desc == "Exclusive Rights Signing"].to_dict(
            "records"
        )
        size = len(data)
    else:
        with path.open(encoding="utf-8-sig") as f:
            src = csv.DictReader(f)
            rows = [
                r for r in src if r["transaction_desc"] == "Exclusive Rights Signing"
            ]
            size = src.line_num - 1
    if not rows:
        raise ValueError("Missing historical signings")
    sid = "scrape"
    begin(
        db,
        sid,
        "NFL.com scrape",
        None,
        "",
        "https://www.nfl.com/transactions/",
        checked,
        size,
    )
    teams = defaultdict(set)
    for day, person, team in db.execute(
        "SELECT day,person,team FROM evidence WHERE source LIKE 'verse:%'"
    ):
        teams[day, person].add(team)
    codes = defaultdict(set)
    for r in rows:
        found = teams[str(r["date"]), key(r["player_name"])]
        if len(found) == 1:
            codes[r["to_team"]].update(found)
    for r in rows:
        day, raw, name = str(r["date"]), r["to_team"], r["player_name"]
        if len(codes[raw]) != 1:
            raise ValueError(f"Unresolved historical nickname: {raw}")
        (team,) = codes[raw]
        # Reviewed Seattle CB, same team/date and ESB JAC000004.
        if (day, team, name) == ("2023-04-17", "SEA", "Mike Jackson"):
            name = "Michael Jackson"
        add(db, sid, day, team, "erfa_signed", name, r["player_name"], raw, r["row_id"])


def player_index(raw):
    players = {}
    for r in csv.DictReader(io.StringIO(gzip.decompress(raw).decode("utf-8-sig"))):
        name = r["display_name"]
        if name and " " in name:
            players[key(name)] = name
    if len(players) < 10000:
        raise ValueError("Player lookup incomplete")
    # Exact spellings verified in club logs, including players absent from the roster file.
    for name in (ROOT / "config/nfl_club_names.txt").read_text().splitlines():
        players.setdefault(key(name), name)
    return players


def names(text, players):
    text = re.sub(r"['’]s\b", "", text).replace("BayronMatos", "Bayron Matos")
    words = re.findall(r"[A-Za-zÀ-ž.'’-]+", text)
    result = []
    i = 0
    while i < len(words):
        for n in range(min(4, len(words) - i), 1, -1):
            match = players.get(key(" ".join(words[i : i + n])))
            if match:
                result.append(match)
                i += n
                break
        else:
            i += 1
    return result


FUTURE = r'\b(?:futures?[/ -]+reserve|reserve[ /-]+futures?\b|futures?["”\x27]? (?:20\d\d )?(?:contract|deal)s?\b)'
ERFA = r"\b(?:erfas?|exclusive[ -]rights?)\b"
RFA = r"\b(?:rfas?|restricted free agents?)\b"
TAG = r"\bfranchise (?:tag|player|designation|tender)\b"
OPTION = r"\b(?:5th|fifth)[ -]year (?:contract )?option"
SIGN = r"\b(?:sign(?:ed|s|ing)?|re-?sign(?:ed|s)?|agree(?:d|s)? to terms)\b"
TENDER = r"\b(?:tender\w*|qualifying offers?|minimum salary offers?)\b"


def classify(text):
    t = text.lower()
    if re.search(
        r"\b(?:rescind\w*|waive\w*|release[ds]?|declined to tender|non-tender\w*|did not|expired|not tendered|signed off|terminated|withdrew)\b",
        t,
    ):
        return None
    if "coach" in t or "renegotiated contract" in t:
        return None
    if re.search(FUTURE, t):
        if re.search(
            r"\b(?:from|off) (?:the )?reserve|activated|reverted|previously", t
        ):
            return None
        if re.search(SIGN + r"|\badded\b|(?:to a|-) reserve/future", t):
            return "future"
        return None
    if re.search(OPTION, t):
        if re.search(r"declin|didn.t exercise|will not exercise", t):
            return "option_declined"
        if re.search(r"exercis|pick(?:ed)? up", t):
            return "option"
        return None
    if re.search(TAG, t):
        if re.search(
            r"\b(?:placed?|designate[ds]?|tagged|applied|used)\b", t
        ) and not re.search(SIGN, t):
            return "franchise"
        return None
    if re.search(r"\bextension[s]?\b", t) and re.search(
        SIGN + r"|\bagree[ds]?\b|\bextended\b", t
    ):
        return "extension"
    erfa, rfa = bool(re.search(ERFA, t)), bool(re.search(RFA, t))
    if erfa == rfa:
        return None
    prefix = "erfa" if erfa else "rfa"
    if re.search(SIGN, t):
        if erfa or re.search(TENDER, t):
            return prefix + "_signed"
    elif re.search(TENDER, t):
        return prefix + "_tender"
    return None


def clauses(text):
    # Preserve initials and suffixes. Separate different transactions on one line.
    text = re.sub(r"\b(Jr|Sr)\.", r"\1", text)
    text = re.sub(
        r"(?i)(tendered restricted free agent [^,;]+) and (exclusive rights free agent )",
        r"\1; Tendered \2",
        text,
    )
    return re.split(
        r"\s*;\s*|(?<!\b[A-Za-z])\.\s+(?=[A-Z])|(?:, | and |, and )(?=(?:re-?signed|signed|placed|tendered|released|waived|exercised|terminated|activated|extended|acquired|traded)\b)",
        text,
        flags=re.IGNORECASE,
    )


def club(db, team, year, checked, cache, players):
    sid = f"club:{team}:{year}"
    url = f"https://www.{SITES[team]}/team/transactions/{year}"
    raw = fetch(url, cache, f"{team}-{year}.html")
    soup = BeautifulSoup(raw.decode("utf-8"), "html.parser")
    selected = {v.get_text(strip=True) for v in soup.select("option[selected]")}
    cells = soup.select("td.nfl-c-transactions-report__date")
    if str(year) not in selected or not cells:
        raise ValueError("No dated transaction table for requested year")
    begin(db, sid, "club", year, team, url, checked, len(cells))
    for cell in cells:
        md = cell.get_text(strip=True)
        try:
            day = datetime.strptime(f"{year}/{md}", "%Y/%m/%d").date().isoformat()
        except ValueError:
            db.execute("INSERT INTO review VALUES (?,?,?,?)", (sid, "", "date", md))
            continue
        desc = cell.find_next_sibling("td")
        if desc is None:
            raise ValueError("Missing transaction description")
        line = " ".join(desc.get_text(" ", strip=True).split())
        for part in clauses(line):
            if (
                md[:2] in ("01", "02", "03", "04", "05")
                and re.search(r"(?i)\bre-?signed\b", part)
                and not re.search(
                    r"(?i)practice squad|extension|futures?|waiver|unrestricted|restricted free|released|trade|draft|tender|exclusive|erfa",
                    part,
                )
            ):
                for player in names(part, players):
                    candidate(db, sid, day, team, player, part)
            if not re.search(
                rf"{FUTURE}|{ERFA}|{RFA}|{TAG}|{OPTION}|\bextensions?\b|{TENDER}",
                part,
                re.IGNORECASE,
            ):
                continue
            kind = classify(part)
            people = names(part, players)
            if (
                kind != "future"
                and len(people) > 1
                and re.search(
                    r"\b(?:ufa|unrestricted|trade|draft|practice squad)\b",
                    part,
                    re.IGNORECASE,
                )
            ):
                kind = None
            if (
                kind in ("extension", "franchise")
                and len(people) > 1
                and not re.search(r"options|extensions", part, re.IGNORECASE)
            ):
                kind = None
            expected = re.search(r"\b(\d{1,2}) (?:players|free agents|to )", part)
            if (
                not kind
                or not people
                or (expected and int(expected[1]) != len(people))
                or (kind == "future" and part.count(",") > len(people))
            ):
                db.execute(
                    "INSERT INTO review VALUES(?,?,?,?)",
                    (sid, day, "ambiguous" if not kind else "check names", part),
                )
            if kind:
                for player in people:
                    add(db, sid, day, team, kind, player, part)


def candidate(db, sid, day, team, player, detail):
    db.execute(
        "INSERT OR IGNORE INTO candidates VALUES(?,?,?,?,?,?)",
        (sid, day, team, player, key(player), detail),
    )


def espn(db, team, year, checked, rows, players):
    url = reports.espn_url(team, year)
    sid = f"espn:{team}:{year}"
    begin(db, sid, "ESPN", year, team, url, checked, len(rows))
    for day, line in rows:
        if not re.search(ERFA, line, re.IGNORECASE):
            continue
        # Seattle reported both RFA and ERFA acceptances in one sentence.
        for part in clauses(
            re.sub(r"(?i)restricted tenders, and ", "restricted tenders; ", line)
        ):
            if classify(part) != "erfa_signed" or not re.search(
                r"(?i)\b(?:re-?)?signed\b", part
            ):
                continue
            for player in report_names(part, players):
                candidate(db, sid, day, team, player, part)


def report_names(line, players):
    # Distinct spellings found in the supplemental reports. Preserve the original in detail.
    for alias, official in [
        ("Trystan Colon-Castillo", "Trystan Colon"),
        ("Jody Fortson", "Joseph Fortson"),
        ("Joe Fortson", "Joseph Fortson"),
        ("Cole Van Lenen", "Cole Van Lanen"),
        ("Daniel Whalen", "Daniel Whelan"),
        ("Dax Hill", "Daxton Hill"),
        ("Jon Rattigan", "Jon Rhattigan"),
        ("Christian Ellis,", "Christian Elliss,"),
        ("Marcelino McCrary-Bal ", "Marcelino McCrary-Ball "),
    ]:
        line = line.replace(alias, official)
    return names(line, players)


def roundup(db, year, checked, cache, players, teams, slug, url):
    sid = f"pfr:{slug}:{year}"
    day, items = reports.report(fetch(url, cache, f"r{year}-{slug}"), year, teams)
    if "fifth-year-option" in slug and len(items) < 10:
        raise ValueError("Option tracker incomplete")
    begin(db, sid, "Pro Football Rumors", year, "", url, checked, 1)
    for team, kind, line in items:
        people = report_names(line, players)
        if kind == "re_sign":
            if team:
                for player in people:
                    candidate(db, sid, day, team, player, "Re-signed · " + line)
            continue
        if not team or not people or len(people) < len(re.split("[,;]", line)):
            db.execute(
                "INSERT INTO review VALUES(?,?,?,?)",
                (sid, day, "check names", f"{team or '?'} {kind} {line}"),
            )
        if not team:
            continue
        for player in people:
            # Conflicting RFA labels against explicit league ERFA records and
            # the Chiefs' withdrawn exclusive tender for Cole Christiansen.
            if kind == "rfa_tender" and (
                slug == "rfa-erfa-tender-decisions-3-12-24"
                or db.execute(
                    "SELECT 1 FROM evidence WHERE team=? AND person=? AND day LIKE ? AND kind='erfa_signed' AND source LIKE 'verse:%'",
                    (team, key(player), f"{year}-%"),
                ).fetchone()
            ):
                db.execute(
                    "INSERT INTO review VALUES(?,?,?,?)",
                    (sid, day, "conflicting tender", f"{team} {player}"),
                )
                continue
            add(db, sid, day, team, kind, player, f"{kind} · {line}")


def supplement(db, args, today, players):
    checked = today.isoformat()
    teams = reports.team_names(fetch(reports.TEAMS, args.cache, "teams.csv"))
    for year in range(2021 if args.backfill else today.year - 1, today.year + 1):
        try:
            rows = reports.espn_rows(
                year, lambda url, name: fetch(url, args.cache, name)
            )
        except (ValueError, OSError, KeyError, TypeError) as exc:
            print(f"::warning::ESPN {year} {exc}")
            db.execute(
                "UPDATE sources SET status='stale' WHERE provider='ESPN' AND year=?",
                (year,),
            )
        else:
            for team in sorted(MFL_TEAMS):
                sid = f"espn:{team}:{year}"
                try:
                    espn(db, team, year, checked, rows[team], players)
                except ValueError as exc:
                    print(f"::warning::{sid} {exc}")
                    db.execute("UPDATE sources SET status='stale' WHERE id=?", (sid,))
        # Daily reports are snapshots. Discover new articles each run. Refresh
        # the editable option tracker through June and all reports on backfill.
        url = f"{reports.PFR}/sitemap-posttype-post.{year}.xml"
        try:
            index = fetch(url, args.cache, f"pf{year % 100}")
            links = list(reports.articles(index, year))
        except (OSError, ValueError) as exc:
            print(f"::warning::Pro Football Rumors index {year} {exc}")
            continue
        failures = 0
        for slug, url in links:
            sid = f"pfr:{slug}:{year}"
            if (
                not args.backfill
                and not ("option" in slug and year == today.year and today.month <= 6)
                and db.execute(
                    "SELECT 1 FROM sources WHERE id=? AND status='read'", (sid,)
                ).fetchone()
            ):
                continue
            if not args.cache:
                time.sleep(1)
            try:
                roundup(db, year, checked, args.cache, players, teams, slug, url)
            except (OSError, ValueError) as exc:
                print(f"::warning::{sid} {exc}")
                db.execute("UPDATE sources SET status='stale' WHERE id=?", (sid,))
                failures += 1
                if failures >= 3 and not args.cache:
                    print(f"::warning::Pausing supplemental reports for {year}")
                    break


def reconcile(db):
    """Require explicit ERFA wording and a signed contract for the same player."""
    db.execute("DELETE FROM withdrawals")
    with (ROOT / "data/nfl_contracts/withdrawals.csv").open() as rows:
        for day, team, player, url in list(csv.reader(rows))[1:]:
            db.execute(
                "INSERT INTO withdrawals VALUES(?,?,?,?,?)",
                (
                    date.fromisoformat(day).year,
                    mfl_team(team, strict=True),
                    key(player),
                    day,
                    url,
                ),
            )
    db.execute("DELETE FROM evidence WHERE ref='paired'")
    db.execute("DELETE FROM review WHERE reason='unverified ESPN signing'")
    # Rebuild joins even on offline refresh. A tender alone never creates a signing.
    signed = set()
    tenders = defaultdict(list)
    restricted = {
        (str(y), t, p)
        for y, t, p in db.execute("SELECT year,team,person FROM withdrawals")
    }
    for day, team, person, kind, sid in db.execute(
        "SELECT day,team,person,kind,source FROM evidence WHERE day>='2021' AND kind IN ('erfa_signed','erfa_tender','rfa_signed','rfa_tender')"
    ):
        ident = day[:4], team, person
        if kind == "erfa_signed":
            signed.add(ident)
        elif kind == "erfa_tender":
            tenders[ident].append((date.fromisoformat(day), sid))
        else:
            restricted.add(ident)
    secondary = defaultdict(list)
    for source, day, team, player, person, detail in db.execute(
        "SELECT * FROM candidates WHERE source LIKE 'espn:%'"
    ):
        if (day[:4], team, player) == ("2021", "MIA", "Jamal Perry"):
            player = "Jomal Wiltz"
        secondary[day[:4], team, key(player)].append((source, day, player, detail))
    for source, day, team, player, person, detail in db.execute(
        "SELECT * FROM candidates WHERE source LIKE 'club:%' OR source LIKE 'pfr:%' ORDER BY source,day"
    ):
        ident = day[:4], team, person
        if ident in signed or ident in restricted:
            continue
        when = date.fromisoformat(day)
        # At least one side of a match must be an official club record.
        club = source.startswith("club:")
        tender = any(
            (club or sid.startswith("club:")) and 0 <= (when - stamp).days <= 60
            for stamp, sid in tenders[ident]
        )
        espn_match = club and any(
            abs((when - date.fromisoformat(d)).days) <= 7
            for _, d, _, _ in secondary[ident]
        )
        if tender or espn_match:
            add(db, source, day, team, "erfa_signed", player, detail, ref="paired")
            signed.add(ident)
    for ident, observations in secondary.items():
        for source, day, player, detail in observations:
            if ident in signed:
                add(
                    db,
                    source,
                    day,
                    ident[1],
                    "erfa_signed",
                    player,
                    detail,
                    ref="paired",
                )
            else:
                db.execute(
                    "INSERT INTO review VALUES(?,?,?,?)",
                    (source, day, "unverified ESPN signing", detail),
                )


def collect(db, args, today):
    if set(SITES) != MFL_TEAMS:
        raise ValueError("Expected 32 teams")
    checked = today.isoformat()
    first = 1990 if args.backfill else today.year - 1
    for year in range(first, today.year + 1):
        # Before the league rollover, the current season file may not exist.
        if (
            year == today.year
            and today.month < 4
            and not db.execute(
                "SELECT 1 FROM sources WHERE id=?", (f"verse:{year}",)
            ).fetchone()
        ):
            continue
        verse(db, year, checked, args.cache)
    if args.original:
        original(db, args.original, checked)
    if not db.execute("SELECT 1 FROM evidence WHERE source='scrape'").fetchone():
        raise ValueError("First build needs --backfill --original PATH")
    players = player_index(
        fetch(RELEASE + "players/players.csv.gz", args.cache, "players.csv.gz")
    )
    for year in range(2021 if args.backfill else today.year - 1, today.year + 1):
        good = 0
        for team in sorted(SITES):
            sid = f"club:{team}:{year}"
            try:
                db.execute("SAVEPOINT club")
                before = db.execute(
                    "SELECT count(*) FROM evidence WHERE source=? AND ref!='paired'",
                    (sid,),
                ).fetchone()[0]
                club(db, team, year, checked, args.cache, players)
                after = db.execute(
                    "SELECT count(*) FROM evidence WHERE source=? AND ref!='paired'",
                    (sid,),
                ).fetchone()[0]
                if before >= 5 and after < before * 0.8:
                    raise ValueError("Abrupt decrease in recognized player evidence")
                good += 1
            except (OSError, ValueError) as e:
                db.execute("ROLLBACK TO club")
                print(f"::warning::{sid} {e}")
                if not db.execute(
                    "UPDATE sources SET status=CASE WHEN input_rows=0 THEN 'unavailable' ELSE 'stale' END WHERE id=?",
                    (sid,),
                ).rowcount:
                    url = f"https://www.{SITES[team]}/team/transactions/{year}"
                    db.execute(
                        "INSERT INTO sources VALUES(?,?,?,?,?,?,?,?)",
                        (sid, "club", year, team, url, checked, "unavailable", 0),
                    )
            finally:
                db.execute("RELEASE club")
        if good < 24 and (year < today.year or today.month > 1):
            raise ValueError("Too many failed clubs. Preserve previous release.")
    supplement(db, args, today, players)
    reconcile(db)
    db.commit()
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("Database integrity")
    if (
        db.execute("SELECT count(*) FROM events WHERE kind='erfa_signed'").fetchone()[0]
        < 2700
    ):
        raise ValueError("ERFA backfill missing")
    if (
        db.execute("SELECT count(*) FROM events WHERE kind='future'").fetchone()[0]
        < 1900
    ):
        raise ValueError("Futures backfill missing")


def comparisons(db):
    """Join independent league aggregates. No row means unknown, never zero."""
    adl = json.loads((ROOT / "data/nfl_contracts/adl.json").read_text())
    db.executescript("""
    CREATE TABLE IF NOT EXISTS adl_annual (
        year INTEGER, kind TEXT, observed INTEGER CHECK(observed>0),
        teams INTEGER CHECK(teams BETWEEN 1 AND 32 AND teams<=observed),
        checked TEXT NOT NULL, PRIMARY KEY(year,kind)
    );
    DELETE FROM adl_annual;
    CREATE VIEW IF NOT EXISTS contract_comparison AS
      WITH years AS (SELECT DISTINCT year FROM adl_annual UNION SELECT year FROM annual WHERE year >= 2021),
           kinds AS (SELECT DISTINCT kind FROM annual)
      SELECT y.year, k.kind, a.observed AS adl_count, n.observed AS nfl_observed,
             a.observed - n.observed AS adl_minus_nfl, a.teams AS adl_teams,
             n.teams AS nfl_teams, a.checked AS adl_checked
      FROM years y CROSS JOIN kinds k
      LEFT JOIN adl_annual a ON a.year=y.year AND a.kind=k.kind
      LEFT JOIN annual n ON n.year=y.year AND n.kind=k.kind;
    """)
    for year, record in adl.items():
        for kind, (count, teams) in record["counts"].items():
            db.execute(
                "INSERT INTO adl_annual VALUES(?,?,?,?,?)",
                (int(year), kind, count, teams, record["checked"]),
            )
    db.commit()
    return adl


def publish(db, archive=ARCHIVE, page=PAGE):
    adl = comparisons(db)
    db.execute("VACUUM")
    sources = {
        sid: [provider, url, status, checked, rows]
        for sid, provider, url, status, checked, rows in db.execute(
            "SELECT id,provider,url,status,checked,input_rows FROM sources ORDER BY id"
        )
    }
    audit = defaultdict(dict)
    totals = defaultdict(lambda: defaultdict(int))
    for year, team, name, basis, ids, url in db.execute(
        "SELECT year,team,player,basis,tender_sources,withdrawal_url FROM erfa_audit ORDER BY year,team,player"
    ):
        totals[year][basis] += 1
        audit[year][team + " " + name] = [basis, ids, url]
    data = {
        "audit": audit,
        "labels": LABELS,
        "adl": adl,
        "sources": sources,
        "rows": list(
            db.execute(
                "SELECT year,team,kind,player,first_report,sources FROM events ORDER BY year DESC,team,player,kind"
            )
        ),
        "review": list(
            db.execute(
                "SELECT source,day,reason,detail FROM review ORDER BY day DESC,source"
            )
        ),
    }
    template = (ROOT / "R/nfl_contracts.html").read_text()
    html = template.replace(
        "CONTRACT_DATA", json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    )
    archive.parent.mkdir(parents=True, exist_ok=True)
    with (archive.parent / "contract-comparisons.csv").open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        result = db.execute("SELECT * FROM contract_comparison ORDER BY year DESC,kind")
        writer.writerow(
            [col[0] for col in result.description]
            + [
                "adl_basis",
                "nfl_coverage",
                "erfa_league",
                "erfa_additional_direct",
                "erfa_matched",
                "erfa_unresolved_tenders",
                "erfa_withdrawn",
            ]
        )
        basis = {
            "future": "R/F auction wins",
            "erfa_signed": "Automatic one-year ERFA contracts",
            "erfa_tender": "ERFA designations",
            "extension": "Standard EXT only",
            "rfa_signed": "Proxy - original high bidder retained",
            "rfa_tender": "RFA auction ledger",
            "franchise": "EFT and NEFT",
            "option": "5YO declarations",
            "option_declined": "Not recorded",
        }
        for row in result:
            breakdown = [None] * 5
            if row[1] == "erfa_signed" and row[0] in totals:
                breakdown = [
                    totals[row[0]][k]
                    for k in (
                        "league",
                        "supplement",
                        "matched",
                        "unresolved",
                        "withdrawn",
                    )
                ]
                if sum(breakdown[:3]) != row[3]:
                    raise ValueError("ERFA coverage does not reconcile")
            writer.writerow([*row, basis[row[1]], "Partial", *breakdown])
    temp = archive.with_suffix(".tmp")
    temp.write_bytes(gzip.compress(db.serialize(), mtime=0))
    temp.replace(archive)
    page.write_text(html)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="Fetch all seasons, including club archives since 2021",
    )
    parser.add_argument(
        "--original",
        type=Path,
        help="Local NFL.com RDS or CSV, only needed for first import",
    )
    parser.add_argument("--cache", type=Path, help="Read local files only")
    parser.add_argument("--render", action="store_true", help="Rebuild HTML offline")
    args = parser.parse_args()
    db = sqlite3.connect(":memory:")
    if ARCHIVE.exists():
        db.deserialize(gzip.decompress(ARCHIVE.read_bytes()))
    elif not (args.backfill and args.original):
        parser.error("Missing archive. Supply --backfill --original.")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    if not args.render:
        collect(db, args, datetime.now(UTC).date())
    publish(db)
    print(
        db.execute("select count(*) from events").fetchone()[0], "player/team decisions"
    )


if __name__ == "__main__":
    main()
