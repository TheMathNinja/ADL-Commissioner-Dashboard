"""Resolve ADL XII-D from timestamped MFL observations, keyed by player ID.

A player can have two ADL contracts but only one NFL designation. Never infer
release status from today's player record or apply a later suspension backwards.
"""
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

DAY = 86400
SUSPENDED = {"S", "(S)", "SUSP", "SUSPENDED"}


def epoch(value):
    stamp = datetime.fromisoformat(value.replace(" UTC", "+00:00").replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Missing MFL observation timezone")
    return stamp.timestamp()


def history(root, season, ids):
    records = defaultdict(set)
    base = root / "commissioner_alerts"
    files = (root / "roster_snapshots").glob(f"saladj_roster_snapshot_{season}_????????_??????.csv")
    tags = (base / "designation_snapshots" / str(season)).glob("week*/designation_snapshot_*.csv")
    for paths, time_field in ((files, "snapshot_time"), (tags, "captured_at")):
        for path in paths:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = csv.reader(stream)
                names = next(rows)
                if "player_status" not in names:  # Early offseason rosters lacked this field.
                    continue
                pid, status, when, year = map(names.index, ("player_id", "player_status", time_field, "season"))
                for row in rows:
                    if row and row[pid] in ids and row[year] == str(season):
                        records[row[pid]].add((epoch(row[when]), row[status].strip().upper()))
    for path in (base / "mfl_pregame_designations" / str(season)).glob("week*/mfl_*.json"):
        snapshot = json.loads(path.read_text())
        if snapshot["source"] != "mfl-injuries" or int(snapshot["season"]) != season:
            raise ValueError("Unexpected MFL snapshot identity")
        when = epoch(snapshot["observedAt"])
        for entry in snapshot["injuries"]:
            if entry["player_id"] in ids:
                records[entry["player_id"]].add((when, entry["player_status"].strip().upper()))
    return records


def resolve(observations, drop):
    before = sorted((t, s) for t, s in observations if t <= drop)
    marked = [(t, s) for t, s in before if s]
    if marked and marked[-1][1] in SUSPENDED:
        when = marked[-1][0]
        if drop - when <= DAY:
            # A later blank can be either a clearance or missing feed data.
            if any(t >= when and s not in SUSPENDED for t, s in before):
                return "review"
            return "suspended"
        if drop - when <= 7 * DAY:
            return "review"
    if marked and drop - marked[-1][0] <= DAY and any(t == marked[-1][0] and s in SUSPENDED for t, s in marked):
        return "review"
    if any(drop < t <= drop + DAY and s in SUSPENDED for t, s in observations):
        return "review"
    if not before or drop - before[-1][0] > DAY:
        return "unknown"
    return "ordinary"


def classify(root, season, events):
    records = history(root, season, {event["id"] for event in events})
    return [resolve(records[event["id"]], int(event["release"])) for event in events]


if __name__ == "__main__":
    with open(sys.argv[3], newline="") as source:
        for decision in classify(Path(sys.argv[1]), int(sys.argv[2]), list(csv.DictReader(source))):
            print(decision)
