"""Shared job-local MFL budget. Only anonymous directory exports can be reused."""
import atexit
import collections
import re
import email.utils
import hashlib
import functools
import io
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager


# Operational Actions steps explicitly bind one server-side role. A missing
# secret in such a step is an error. Keep the standalone budget for local runs.
class CoordinationError(RuntimeError):
    pass


class _PermitUnavailable(CoordinationError):
    """Transient pre-send failure. Never used for feedback, reads or denials."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _remote():
    entry = os.path.basename(sys.argv[0])
    return ("MFL_ACTIONS_TOKEN" in os.environ
            and not entry.startswith(("test_", "test-"))
            and not (entry == "__main__.py" and "unittest" in sys.argv[0]))


def _workload():
    # Only scheduled background jobs opt into load shedding.
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        name = os.environ.get("GITHUB_WORKFLOW")
        if name in ("Refresh official NFL player photos", "Refresh matchup editorial selection"):
            return "optional"
        if name == "Check EXT rosters":
            return "routine"
    return "essential"


# Share only the earliest possible poll time within this process. No permits,
# identities, requests or results are cached. Reports never wait for this lock.
_permit_lock = threading.Lock()
_poll_after = 0.0


# Aggregate counts in the existing Actions log only. Never log URLs, tokens or IDs.
_counts = collections.Counter()


@atexit.register
def _summary():
    if _counts and os.getenv("GITHUB_ACTIONS") == "true" and _remote():
        print("MFL_PACING_V1 " + json.dumps(dict(_counts), sort_keys=True), file=sys.stderr)


def _paced_comparison(req):
    # The scheduled EXT diff reads only two anonymous ADL feeds. Use the
    # live Watch's per-job clock. The downstream rebuild stays coordinated.
    return (_workload() == "routine" and re.fullmatch(
        r"https://(?:api|www46)\.myfantasyleague\.com/[0-9]{4}/export\?TYPE=(?:league|rosters)&L=60206&JSON=1",
        req.full_url) is not None)


def _anonymous(req):
    p = urllib.parse.urlsplit(req.full_url)
    if (p.scheme != "https" or p.netloc not in ("api.myfantasyleague.com", "www46.myfantasyleague.com", "www43.myfantasyleague.com") or p.fragment
            or req.get_method() != "GET" or req.data is not None
            or any(k.lower() not in ("user-agent", "accept") for k, _ in req.header_items())):
        return False
    if p.netloc == "api.myfantasyleague.com" and not p.query and re.fullmatch(r"/fflnetdynamic[0-9]{4}/(?:nfl_sched\.json|live_stats_idp_[0-9]{2}\.txt)", p.path):
        return True
    if not re.fullmatch(r"/[0-9]{4}/export", p.path):
        return False
    fields = urllib.parse.parse_qs(p.query, keep_blank_values=True)
    if any(len(values) != 1 for values in fields.values()):
        return False
    if fields.pop("JSON", None) != ["1"]:
        return False
    kind = fields.pop("TYPE", [""])[0]
    if kind not in ("nflSchedule", "injuries", "liveScoring", "rules", "league", "rosters",
                    "weeklyResults", "playerScores", "projectedScores", "players", "nflByeWeeks"):
        return False
    league = fields.pop("L", None)
    if p.netloc != "api.myfantasyleague.com" and league != (
            ["60206"] if p.hostname.startswith("www46.") else ["22686"]):
        return False
    if league not in (["60206"], ["22686"]) and (
            league is not None or kind not in ("nflSchedule", "injuries", "players", "nflByeWeeks")):
        return False
    return all(k in ("W", "COUNT", "DETAILS", "_", "FRANCHISE") and re.fullmatch("[0-9]{1,15}", v[0])
               for k, v in fields.items())


class _Grant(str):
    held_ms = 0


class _ReferenceBytes(bytes):
    expires = 0


def _control(path, data, timeout):
    _counts["coordinator_" + path] += 1
    global _poll_after
    token = os.environ.get("MFL_ACTIONS_TOKEN", "")
    if len(token) < 32:
        raise CoordinationError("MFL Actions secret missing; request withheld")
    req = urllib.request.Request(
        "https://league-mfl-budget.fili-mikey.workers.dev/" + path,
        json.dumps(data).encode(), headers={"X-Client": "actions", "X-MFL-Work": _workload(),
        "User-Agent": "MFL-Shared-Actions/1.0",
        "Content-Type": "application/json", "Authorization": "Bearer " + token})
    try:
        try:
            if path == "permit":
                if timeout >= 6.5:
                    req.add_header("X-MFL-Queue", "v1")
                sent = time.monotonic()
            response = urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if path == "permit":
                _counts["permit_http_" + str(exc.code)] += 1
                if exc.code in (502, 503, 504) and (exc.headers or {}).get("Retry-After") is None:
                    exc.close()
                    raise _PermitUnavailable("Permit service temporarily unavailable") from None
            if exc.code != 429 or path not in ("permit", "read"):
                exc.close()
                raise
            response = exc
        with response:
            if path == "read" and response.status == 200:
                raw = _ReferenceBytes(response.read())
                expiry = response.headers.get("X-Reference-Until", "")
                if re.fullmatch(r"[0-9]{13}", expiry):
                    raw.expires = int(expiry)/1000
                return raw
            obj = json.loads(response.read(2048))
            if response.status == 429:
                _counts["coordinator_wait"] += 1
                ms = obj["wait"]
                if type(ms) is int and 0 < ms <= 60000:
                    if path == "permit":
                        _poll_after = time.monotonic() + ms / 1000
                    return ms
            elif response.status == 200:
                if path == "report" and obj.get("accepted") is True:
                    return True
                if path == "permit" and isinstance(obj.get("token"), str) and 16 <= len(obj["token"]) <= 128:
                    # The coordinator reserves >=1s after it receives the poll.
                    # Count network and upstream time toward that slot.
                    held = obj.get("heldMs", 0)
                    if type(held) is not int or not 0 <= held < 5500 or (held and timeout < 6.5):
                        raise CoordinationError("Invalid permit timing")
                    _poll_after = sent + held / 1000 + 1
                    grant = _Grant(obj["token"])
                    grant.held_ms = held
                    return grant
    except _PermitUnavailable:
        raise
    except Exception as exc:
        if path == "permit":
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (TimeoutError, ConnectionResetError)):
                _counts["permit_transport"] += 1
                raise _PermitUnavailable("Permit transport unavailable") from None
            _counts["permit_unverified"] += 1
    raise CoordinationError("MFL coordinator unavailable; request withheld")


def _reference(req):
    # Only public directory requests already eligible for anonymous caching.
    p = urllib.parse.urlsplit(req.full_url)
    if (p.scheme != "https" or p.netloc != "api.myfantasyleague.com"
            or p.path != "/2026/export" or p.fragment or req.get_method() != "GET"
            or req.data is not None or any(k.lower() != "user-agent" for k, _ in req.header_items())):
        return None
    q = urllib.parse.parse_qs(p.query, keep_blank_values=True)
    if (q.get("JSON") != ["1"] or q.get("TYPE") not in (["players"], ["nflByeWeeks"])
            or set(q) - {"JSON", "TYPE", "L", "DETAILS"} or q.get("L") not in (["60206"], ["22686"])):
        return None
    data = dict(kind=q["TYPE"][0], league=q["L"][0], season=2026)
    if "DETAILS" in q:
        if q["DETAILS"] != ["1"] or data["kind"] != "players":
            return None
        data["details"] = True
    return data


def _public_read(spec, timeout):
    import random
    end = time.monotonic() + min(timeout, 60)
    attempts = {"optional": 4, "routine": 8}.get(_workload(), 32)
    for attempt in range(attempts):
        left = end - time.monotonic()
        if left <= 0:
            break
        raw = _control("read", spec, left)
        if isinstance(raw, bytes):
            data = json.loads(raw)
            kind = spec["kind"]
            group = data.get(kind) if isinstance(data, dict) else None
            rows = group.get("player" if kind == "players" else "team") if isinstance(group, dict) else None
            if (not isinstance(rows, list) or not rows or data.get("error")
                    or not all(isinstance(row, dict) and row.get("id") is not None for row in rows)):
                raise CoordinationError("Invalid public reference")
            result = io.BytesIO(raw)
            result.expires = getattr(raw, "expires", 0)
            return result
        delay = raw / 1000 + random.uniform(0, .09)
        if attempt + 1 == attempts or time.monotonic() + delay >= end:
            break
        time.sleep(delay)
    raise CoordinationError("Public reference deferred")


def _grant():
    import random
    end = time.monotonic() + 60
    stale = 0
    retried = False
    lane = _workload()
    probes = {"optional": 4, "routine": 8}.get(lane, 32)
    for attempt in range(probes):
        if not _permit_lock.acquire(blocking=False) and not _permit_lock.acquire(
                timeout=max(0, end - time.monotonic())):
            break
        try:
            started = time.monotonic()
            if _poll_after >= end:
                break
            if started < _poll_after:
                time.sleep(_poll_after - started)
                started = time.monotonic()
            if started >= end:
                break
            try:
                permit = _control("permit", {}, min(7, end-started))
            except _PermitUnavailable:
                # One fresh poll from the existing background allowance. An
                # unknown grant expires before this client can poll again.
                if retried or lane not in ("optional", "routine") or attempt + 1 >= probes:
                    raise
                retried = True
                permit = 2000
        finally:
            _permit_lock.release()
        if isinstance(permit, str):
            received = time.monotonic()
            if received >= end:
                break
            # Only time inside the coordinator BEFORE reservation is credited.
            held = getattr(permit, "held_ms", 0) / 1000
            if received - started + .005 < held or received - started - held > 1:
                # Discard an expired grant. Only a fresh coordinator response
                # can authorize the send. Never retry the MFL operation here.
                stale += 1
                if stale >= 3:
                    break
                continue
            return permit
        if attempt + 1 == probes:
            break
        # Respect the full refusal window. Early polls spend quota even
        # when the coordinator correctly refuses to issue another grant.
        delay = permit / 1000 + random.uniform(0, .090 / (1 + attempt)**2)
        # After repeated contention, target the following one-second
        # slot. Compensate for latency only in the extra wait.
        if attempt >= 2 and permit <= 1000:
            delay += max(0, 1 - (time.monotonic() - started))
        # Background readers yield extra slots after repeated contention.
        # Spread clients across the burst without adding polls or shortening waits.
        if lane in ("routine", "optional") and attempt >= 2 and permit <= 2000:
            delay += random.uniform(1, min(6, attempt + 1))
        if time.monotonic() + delay >= end:
            break
        time.sleep(delay)
    raise CoordinationError("MFL permit deadline exceeded; request withheld")


def _send_once(send):
    permit = _grant()
    status, retry = 599, ""
    try:
        response = send()
        status = response.status
        if status == 429:
            _counts["upstream_429"] += 1
        retry = (response.headers or {}).get("Retry-After", "")
        return response
    finally:
        try:
            _control("report", dict(token=permit, status=status, retry=str(retry or "")[:64]), 3)
        except Exception:
            # Feedback failure must never turn an accepted write into a retry.
            print("::warning::MFL feedback unavailable; preserve original outcome", file=sys.stderr)


class _ActionsHTTPS(urllib.request.HTTPSHandler):
    # Run before the standard HTTPS handler, after cookies and proxy handling.
    handler_order = 450

    def http_open(self, req):
        host = urllib.parse.urlsplit(req.full_url).hostname or ""
        if host == "myfantasyleague.com" or host.endswith(".myfantasyleague.com"):
            raise CoordinationError("MFL requires HTTPS")

    def https_open(self, req):
        host = urllib.parse.urlsplit(req.full_url).hostname or ""
        if host != "myfantasyleague.com" and not host.endswith(".myfantasyleague.com"):
            return super().https_open(req)
        if req is getattr(self, "public_request", None) and not hasattr(req, "redirect_dict"):
            self.public_request = None  # Only the first hop. Redirects need independent permits.
            if self.budget.reserve_public():
                _counts["local_reads"] += 1
                response = super().https_open(req)
                if response.status == 429:
                    _counts["upstream_429"] += 1
                return response
        direct = super().https_open
        return _send_once(lambda: direct(req))


_attach_lock = threading.Lock()


def _coordinated_open(opener, url, *args, **kwargs):
    # Preserve cookie jars, redirect policies and method selection. Each MFL
    # hop gets its own permit even inside an existing OpenerDirector.
    if opener is urllib.request.urlopen:
        client = urllib.request.build_opener(_ActionsHTTPS())
    else:
        client = getattr(opener, "__self__", None)
        if not isinstance(client, urllib.request.OpenerDirector):
            raise CoordinationError("Unsupported MFL transport; request withheld")
        with _attach_lock:
            if not any(isinstance(h, _ActionsHTTPS) for h in client.handlers):
                client.add_handler(_ActionsHTTPS())
    return client.open(url, *args, **kwargs)


@functools.lru_cache(maxsize=2)
def _kickoffs(year):
    import csv
    from datetime import datetime
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "data" / f"nfl_schedule_{year}.csv"
    try:
        with path.open(encoding="utf8") as source:
            return tuple(sorted({datetime.fromisoformat(row["kickoff_et"].replace("Z", "+00:00")).timestamp()
                                 for row in csv.DictReader(source) if row["kickoff_et"].endswith("Z")}))
    except (OSError, ValueError, KeyError, AttributeError):
        return ()


def _read_spacing(now):
    # Live publication and Guardian must keep their existing one-second floor.
    if os.environ.get("GITHUB_WORKFLOW") in (
            "Live Bonus Game Watch", "Guardian required-check coverage",
            "Guardian backup scheduling gate", "Email league workflow failures",
            "Chicago Bears Lineup Guardian", "Chicago Bears Initial Lineup Safety Net"):
        return 1.0
    # Published schedule for pacing only. Sparse checkouts use game spacing.
    times = _kickoffs(time.gmtime(now).tm_year)
    if (times and times[0] <= now <= times[-1]
            and not any(k-3600 <= now < k+16200 for k in times)):
        return 1.0
    return 1.5


class Budget:
    def __init__(self, path=":memory:", clock=time.time, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS pace(id INTEGER PRIMARY KEY, ready REAL, gap REAL)")
        self.db.execute("INSERT OR IGNORE INTO pace VALUES(1,0,1)")
        self.db.execute("CREATE TABLE IF NOT EXISTS directory(key TEXT PRIMARY KEY, expires REAL, raw BLOB)")

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield self.db

    def reserve(self, key=None):
        while True:
            with self.transaction() as db:
                now = self.clock()
                if key:
                    hit = db.execute("SELECT raw FROM directory WHERE key=? AND expires>?", (key, now)).fetchone()
                    if hit:
                        return io.BytesIO(hit[0])
                ready, gap = db.execute("SELECT ready,gap FROM pace").fetchone()
                if ready <= now:
                    db.execute("UPDATE pace SET ready=?", (now+gap,))
                    return None
            if ready-now > 60:
                raise RuntimeError("MFL cooldown exceeds 60s; deferring request")
            self.sleep(ready-now)

    def reserve_public(self):
        # Pace every eligible start on the existing job clock, even after
        # eight reads. Throttle feedback still controls the next available slot.
        end = self.clock() + 60
        while True:
            with self.transaction() as db:
                now = self.clock()
                ready, gap = db.execute("SELECT ready,gap FROM pace").fetchone()
                if ready <= now:
                    db.execute("UPDATE pace SET ready=?", (now + max(gap, _read_spacing(now)),))
                    return True
            if ready > end:
                raise CoordinationError("MFL cooldown exceeds local read window")
            self.sleep(ready-now)

    def feedback(self, status, header=None):
        with self.transaction() as db:
            if status == 429 or (status == 503 and header):
                now = self.clock()
                try:
                    delay = float(int(header))
                except (ValueError, TypeError, OverflowError):
                    try:
                        delay = email.utils.parsedate_to_datetime(header or "").timestamp()-now
                    except (TypeError, ValueError, OverflowError, OSError):
                        delay = 0
                db.execute("UPDATE pace SET ready=max(ready,?+max(6,3*gap,?)),gap=min(16,2*gap)", (now,delay))
            elif isinstance(status,int) and 200 <= status < 300:
                db.execute("UPDATE pace SET gap=max(1,gap*0.9)")

    def open(self, opener, url, *args, **kwargs):
        req = url if isinstance(url, urllib.request.Request) else urllib.request.Request(url)
        parts = urllib.parse.urlsplit(req.full_url)
        if parts.hostname != "myfantasyleague.com" and not (parts.hostname or "").endswith(".myfantasyleague.com"):
            return opener(url,*args,**kwargs)
        fields = urllib.parse.parse_qs(parts.query,keep_blank_values=True)
        kind = fields.get("TYPE",[""])[0]
        key = None
        if (opener is urllib.request.urlopen and req.get_method()=="GET" and not args
                and not kwargs.get("data") and req.data is None and parts.scheme=="https"
                and parts.netloc=="api.myfantasyleague.com" and parts.path.endswith("/export")
                and kind in ("players","nflByeWeeks") and fields.get("JSON")==["1"]
                and set(fields) <= {"TYPE","JSON","L","DETAILS","W"}
                and all(len(v)==1 for v in fields.values())
                and all(h.lower()=="user-agent" for h,_ in req.header_items())):
            key = hashlib.sha256(req.full_url.encode()).hexdigest()
        shared = _remote()
        if shared:
            if parts.scheme != "https":
                raise CoordinationError("MFL requires HTTPS")
            hit = None
            if key:
                with self.transaction() as db:
                    cached = db.execute("SELECT raw FROM directory WHERE key=? AND expires>?", (key, self.clock())).fetchone()
                    if cached:
                        hit = io.BytesIO(cached[0])
        else:
            hit = self.reserve(key)
        if hit is not None:
            _counts["directory_hit"] += 1
            return hit
        if shared and key and set(kwargs) <= {"timeout"}:
            spec = _reference(req)
            timeout = kwargs.get("timeout", 60)
            if spec and isinstance(timeout, (int, float)) and timeout > 0:
                result = _public_read(spec, timeout)
                now = self.clock()
                if now < result.expires <= now+21600 and result.getbuffer().nbytes <= 8000000:
                    with self.transaction() as db:
                        db.execute("DELETE FROM directory WHERE expires<=?", (now,))
                        db.execute("INSERT OR REPLACE INTO directory VALUES(?,?,?)",
                                   (key,result.expires,result.getvalue()))
                return result
        try:
            if (shared and opener is urllib.request.urlopen and not args and set(kwargs) <= {"timeout"}
                    # The dedicated smoke job must exercise grant and feedback even on public inputs.
                    and os.getenv("GITHUB_WORKFLOW") != "Verify shared MFL coordinator"
                    and _anonymous(req) and (_workload() == "essential" or _paced_comparison(req))):
                if len(os.getenv("MFL_ACTIONS_TOKEN", "")) < 32:
                    raise CoordinationError("MFL Actions secret missing; request withheld")
                handler = _ActionsHTTPS()
                handler.public_request, handler.budget = req, self
                response = urllib.request.build_opener(handler).open(req, **kwargs)
            elif shared:
                response = _coordinated_open(opener, url, *args, **kwargs)
            else:
                response = opener(url, *args, **kwargs)
        except urllib.error.HTTPError as error:
            self.feedback(error.code,(error.headers or {}).get("Retry-After"))
            raise
        if not key or getattr(response,"status",None)!=200:
            self.feedback(getattr(response,"status",None) or 200)
            return response
        with response:
            raw = response.read()
            policy = response.headers.get("Cache-Control","").lower()
            cacheable = not any(x in policy for x in ("no-store","private","no-cache","max-age")) and not response.headers.get("Set-Cookie")
        payload = json.loads(raw)
        if cacheable and isinstance(payload,dict) and not payload.get("error") and isinstance(payload.get(kind),dict) and payload[kind].get("player" if kind=="players" else "team"):
            with self.transaction() as db:
                db.execute("DELETE FROM directory WHERE expires<=?",(self.clock(),))
                db.execute("INSERT OR REPLACE INTO directory VALUES(?,?,?)",(key,self.clock()+21600,raw))
        self.feedback(200)
        return io.BytesIO(raw)


def job_budget():
    temp = os.getenv("RUNNER_TEMP")
    # Only share state between operational scripts. Fixture runs never seed a live cache.
    if (temp and os.getenv("GITHUB_ACTIONS")=="true"
            and os.path.dirname(os.path.abspath(sys.argv[0]))==os.path.dirname(os.path.abspath(__file__))
            and not os.path.basename(sys.argv[0]).startswith("test")):
        job = "|".join(os.getenv(k,"") for k in ("GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT","GITHUB_JOB"))
        return Budget(os.path.join(temp,"mfl-"+hashlib.sha256(job.encode()).hexdigest()+".sqlite"))
    return Budget()


guarded_open = job_budget().open
