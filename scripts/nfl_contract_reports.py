"""Read public offseason roundups and transaction logs. Emit facts, not articles."""

import csv
import io
import re
from datetime import datetime
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from nfl_teams import MFL_TEAMS, mfl_team, provider_team

PFR = "https://www.profootballrumors.com"
TEAMS = "https://raw.githubusercontent.com/nflverse/nflverse-pbp/master/teams_colors_logos.csv"


def team_names(raw):
    result = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        code = mfl_team(row["team_abbr"], strict=True)
        for name in (row["team_name"], row["team_nick"]):
            if result.setdefault(name, code) != code:
                raise ValueError("Ambiguous team")
    if set(result.values()) != MFL_TEAMS:
        raise ValueError("Missing team")
    return result


def espn_url(team, year):
    code = provider_team(team, "espn").lower()
    return f"https://www.espn.com/nfl/team/transactions/_/name/{code}/season/{year}"


def espn_rows(raw, team, year):
    doc = BeautifulSoup(raw.decode(), "html.parser")
    canonical = doc.select_one("link[rel=canonical]")
    if (
        not canonical
        or urlsplit(canonical.get("href", "")).path
        != urlsplit(espn_url(team, year)).path
    ):
        raise ValueError("Unexpected ESPN team/year")
    rows = []
    for row in doc.select("tr"):
        cells = row.find_all("td")
        if len(cells) != 2:
            continue
        day = datetime.strptime(cells[0].get_text(strip=True), "%B %d, %Y").date()
        if day.year != year:
            raise ValueError("ESPN season mismatch")
        rows.append((day.isoformat(), " ".join(cells[1].stripped_strings)))
    if not rows:
        raise ValueError("No ESPN transactions")
    return rows


def articles(raw, year):
    # Restrict URLs to this publisher and known article families.
    links = re.findall(
        rf"<loc>({re.escape(PFR)}/{year}/(\d\d)/([a-z0-9-]+))</loc>", raw.decode()
    )
    if not links:
        raise ValueError("Missing annual article index")
    for url, month, slug in sorted(set(links)):
        if (
            ("erfa" in slug and "tender" in slug)
            or re.fullmatch(r"\d{4}-nfl-fifth-year-option-(tracker|results)", slug)
            or (2 <= int(month) <= 6 and slug.startswith("minor-nfl-transactions-"))
        ):
            yield slug, url


def report(raw, year, teams):
    doc = BeautifulSoup(raw.decode(), "html.parser")
    body, date_line = doc.select_one(".entry-content"), doc.select_one(".byline")
    if not body or not date_line or not doc.h1:
        raise ValueError("Unrecognized article")
    stamp = re.search(
        r"[A-Z][a-z]+ \d{1,2}, \d{4}", date_line.get_text(" ", strip=True)
    )
    if not stamp:
        raise ValueError("No article date")
    day = datetime.strptime(stamp[0], "%B %d, %Y").date()
    if day.year != year:
        raise ValueError("Wrong article year")
    return day.isoformat(), list(facts(doc.h1.get_text(strip=True), body, teams))


def facts(title, body, teams):
    # Only structured positive statements. Never carry a heading into another list.
    def team(label):
        # Historical club wording and an April 2022 typo. Resolve via nflverse.
        if label in ("Washington Football Team", "Washington", "Commandeers"):
            label = "Washington Commanders"
        return teams.get(label.strip("* :"))

    if "Fifth-Year Option" in title:
        # Some years have a single numbered list separated by line breaks.
        for br in body.select("br"):
            br.replace_with(" | ")
        for item in body.select("li, p"):
            for line in item.get_text(" ", strip=True).split("|"):
                match = re.fullmatch(
                    r"(?:\d+\.\s*)?[A-Z/]+ (.+?)\s*,\s*([\w ]+?)\**\s*(?:\([^)]*\))?\s*[:–—-]\s*(Exercised|Declined)\b.*",
                    line.strip(),
                )
                if match:
                    player, label, decision = match.groups()
                    kind = "option" if decision == "Exercised" else "option_declined"
                    # The 2023 tracker labels Henderson with his draft team.
                    if (
                        player.strip() == "C.J. Henderson"
                        and label.strip() == "Jaguars"
                    ):
                        label = "Panthers"
                    yield team(label), kind, player
        return
    headline = re.fullmatch(r"(\w+) (.+?) Signs? ERFA Tenders?", title, re.IGNORECASE)
    if headline:
        yield team(headline[1]), "erfa_signed", headline[2]
    for group in body.select("ul"):
        header = group.find_previous_sibling()
        if not header:
            continue
        label = header.get_text(" ", strip=True).rstrip(":").strip()
        if label.lower() in ("tendered", "signed"):
            heading = header.find_previous_sibling()
            match = heading and re.fullmatch(
                r"(E?RFA)s:?", heading.get_text(strip=True), re.IGNORECASE
            )
            if not match:
                continue
            kind = match[1].lower() + (
                "_signed" if label.lower() == "signed" else "_tender"
            )
            for li in group.find_all("li", recursive=False):
                line = li.get_text(" ", strip=True)
                club, sep, players = line.partition(":")
                if not sep:
                    reverse = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", line)
                    if not reverse:
                        continue
                    players, club = reverse.groups()
                yield team(club.strip()), kind, players.strip()
        elif team(label):
            for li in group.find_all("li", recursive=False):
                line = " ".join(li.stripped_strings)
                match = re.fullmatch(
                    r"(?:Re-)?Signed (?:second-round )?\(?(E?RFA)(?: tenders?)?s?\)?\s*:\s*(.+)",
                    line,
                    re.IGNORECASE,
                )
                if match:
                    yield team(label), match[1].lower() + "_signed", match[2]
                elif re.match(r"(?:Re-)?Signed:", line, re.IGNORECASE):
                    if line.lower().startswith("re-signed:") and "(" not in line:
                        yield team(label), "re_sign", line.partition(":")[2].strip()
                    for person in line.partition(":")[2].split(","):
                        match = re.fullmatch(
                            r"(.*?)\s*\((?:second-round )?(E?RFA)(?: tender)?\)",
                            person,
                            re.IGNORECASE,
                        )
                        if match:
                            yield (
                                team(label),
                                match[2].lower() + "_signed",
                                match[1].strip(),
                            )
