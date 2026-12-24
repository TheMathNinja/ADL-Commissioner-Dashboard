"""Shared job-local MFL budget. Only anonymous directory exports can be reused."""
import email.utils
import hashlib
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
        if not (parts.hostname or "").endswith(".myfantasyleague.com"):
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
        hit = self.reserve(key)
        if hit is not None:
            return hit
        try:
            response = opener(url,*args,**kwargs)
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
