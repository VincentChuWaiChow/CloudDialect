#!/usr/bin/env python3
"""Throwaway prototype of UD-4: a run's state in SQLite and its content in files. Synthetic data only.

It says nothing about a power failure, because the tests can only kill the process.
"""

import collections
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time

DAY = 86400
CONTENT_DAYS, AUDIT_DAYS, APPROVAL_DAYS = 30, 180, 30
KINDS = ("input", "candidate", "observations", "evidence", "verification")
# Why a run ends without being accepted, and the state it ends in.
REASONS = {
    "CANCELLED": "cancelled",
    "REJECTED": "rejected",
    "REVOKED": "blocked",
    "INTERRUPTED": "blocked",
    "APPROVAL_EXPIRED": "blocked",
    "BUDGET_EXHAUSTED": "blocked",
    "ACCOUNTING_UNKNOWN": "blocked",
    "CLEANUP_UNCONFIRMED": "blocked",
    "EVIDENCE_IDENTITY_MISMATCH": "blocked",
    "RECOVERY_BLOCKED": "blocked",
}
ACTIVE = ("prepared", "running", "verifying", "stopping")
TERMINAL = ("accepted", "rejected", "blocked", "cancelled")
SETTINGS = {"journal_mode": "DELETE", "synchronous": "EXTRA", "foreign_keys": "ON", "secure_delete": "ON"}
SCHEMA = """
CREATE TABLE run (
    tenant TEXT, project TEXT, run TEXT, state TEXT NOT NULL, reason TEXT, policy TEXT NOT NULL,
    container TEXT, obligations INTEGER NOT NULL, results TEXT, approver TEXT,
    reserved INTEGER NOT NULL, used INTEGER NOT NULL, admitted INTEGER NOT NULL, ended INTEGER,
    content TEXT NOT NULL, events INTEGER NOT NULL, head TEXT NOT NULL,
    PRIMARY KEY (tenant, project, run)) STRICT;
CREATE TABLE file (
    tenant TEXT, project TEXT, run TEXT, kind TEXT, name TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY (tenant, project, run, kind),
    FOREIGN KEY (tenant, project, run) REFERENCES run ON DELETE CASCADE) STRICT;
CREATE TABLE event (
    tenant TEXT, project TEXT, run TEXT, number INTEGER, body TEXT NOT NULL,
    PRIMARY KEY (tenant, project, run, number),
    FOREIGN KEY (tenant, project, run) REFERENCES run ON DELETE CASCADE) STRICT;
"""
KEY = "tenant = ? AND project = ? AND run = ?"

Caller = collections.namedtuple("Caller", "tenant project name")


class Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def text(value):
    return json.dumps(value, sort_keys=True)


def parse(body):
    try:
        value = json.loads(body)
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {}


def folder(who, run):
    return sha256(text([who.tenant, who.project, run]).encode())


def container(who, run, role):
    return f"clouddialect-{folder(who, run)[:32]}-{role}"


def binding(row, files):
    """What an approval is for: the policy, the results and every file of the run."""
    return sha256(text([row["policy"], row["obligations"], row["results"], files]).encode())


def sync(directory):
    handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def create(place):
    """The operator does this once. The core never creates a database by itself."""
    place.mkdir(mode=0o700)
    (place / "files").mkdir()
    with contextlib.closing(sqlite3.connect(place / "db")) as db:
        db.executescript(SCHEMA)
    sync(place)


class Store:
    def __init__(self, place, containers, clock=time.time, policy="policy 1", minimum_free=0):
        self.place, self.containers, self.clock = Path(place), containers, clock
        self.policy, self.minimum_free = policy, minimum_free
        self.guard = threading.RLock()
        self.writing = set()  # Files of steps that are still going on.
        self.doomed = set()  # Runs to stop whose "stopping" couldn't be written.
        self.lock = open(self.place / "lock", "a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise Refused("locked") from None
        self.db = None
        try:
            # Nothing runs yet, so every container is left over. This doesn't need the database.
            left = [name for name in containers.running() if not containers.stop(name)]
            self.connect()
            self.recover(left)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.db:
            self.db.close()
        self.lock.close()

    # Database

    def connect(self):
        try:
            address = (self.place / "db").resolve().as_uri() + "?mode=rw"
            self.db = sqlite3.connect(address, uri=True, isolation_level=None, check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            for name, value in SETTINGS.items():
                self.db.execute(f"PRAGMA {name} = {value}")
            found = [[tuple(row) for row in self.db.execute(f"PRAGMA {name}")] for name in
                     ("integrity_check", "foreign_key_check")]
        except sqlite3.Error:
            raise Refused("RECOVERY_BLOCKED") from None
        if found != [[("ok",)], []]:
            raise Refused("RECOVERY_BLOCKED")

    def query(self, statement, values=()):
        try:
            with self.guard:  # Wait for a step of another thread, which hasn't been committed yet.
                return [dict(row) for row in self.db.execute(statement, values)]
        except sqlite3.Error:
            raise Refused("RECOVERY_BLOCKED") from None

    def write(self, statement, values):
        if not self.db.in_transaction:  # SQLite may have rolled back by itself.
            raise sqlite3.OperationalError("no transaction")
        self.db.execute(statement, values)

    def commit(self):
        self.db.execute("COMMIT")

    @contextlib.contextmanager
    def transaction(self):
        with self.guard:
            try:
                self.db.execute("BEGIN IMMEDIATE")
                yield
                self.commit()
            except BaseException as error:
                with contextlib.suppress(sqlite3.Error):
                    if self.db.in_transaction:
                        self.db.execute("ROLLBACK")
                if not isinstance(error, sqlite3.Error):
                    raise
                code = getattr(error, "sqlite_errorcode", 0) & 0xFF
                damaged = code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
                raise Refused("RECOVERY_BLOCKED" if damaged else "AUDIT_UNAVAILABLE") from None

    def rows(self, table, who, run, order="1"):
        return self.query(f"SELECT * FROM {table} WHERE {KEY} ORDER BY {order}", (who.tenant, who.project, run))

    def row(self, who, run):
        return next(iter(self.rows("run", who, run)), None)

    def file_rows(self, who, run):
        return [[row["kind"], row["name"], row["digest"]] for row in self.rows("file", who, run, "kind")]

    def snapshot(self, row, files):
        return {"run": {name: row[name] for name in row if name not in ("events", "head")}, "files": files}

    def sound(self, who, run, row):
        """Is the chain complete, and do the rows say what its last event says?"""
        events, previous, body = self.rows("event", who, run, "number"), "", {}
        for number, event in enumerate(events, 1):
            body = parse(event["body"])
            if (event["number"], body.get("number"), body.get("previous")) != (number, number, previous):
                return False
            previous = sha256(event["body"].encode())
        now = self.snapshot(row, self.file_rows(who, run))
        return (len(events), previous) == (row["events"], row["head"]) and now.items() <= body.items()

    def step(self, who, run, name, expects, change, file=None):
        """One transaction: the row in its new state, a new file and the event, or nothing at all."""
        key, head = (who.tenant, who.project, run), None
        ending = name in ("stopping", "ended", "expired", "deleted")
        try:
            with self.transaction():
                row, broken = self.row(who, run), False
                if name == "admitted" and row is None:
                    row = dict(zip(("tenant", "project", "run"), key), state=None, reason=None, container=None,
                               results=None, approver=None, ended=None, content="kept", events=0, head="")
                elif row is None:
                    raise Refused("PERMISSION_DENIED")
                elif not self.sound(who, run, row):
                    if not ending:
                        raise Refused("RECOVERY_BLOCKED")
                    broken = True
                # The state of a broken run means nothing. If it hasn't ended, it ends now.
                if row["state"] not in expects and not (broken and row["ended"] is None):
                    raise Refused("state")
                if key in self.doomed and not ending:
                    raise Refused("AUDIT_UNAVAILABLE")
                change(row)
                if broken and name in ("stopping", "ended"):
                    row.update(reason="RECOVERY_BLOCKED", used=row["reserved"])
                    row["state"] = "blocked" if name == "ended" else row["state"]
                if name in ("accepted", "ended"):
                    row["ended"] = int(self.clock())
                files = sorted(self.file_rows(who, run) + ([list(file)] if file else []))
                last = max([event["number"] for event in self.rows("event", who, run)], default=0)
                # A broken chain is never continued. Otherwise this event would make the changed rows valid.
                body = text(self.snapshot(row, files) | {
                    "number": last + 1, "previous": "broken" if broken else row["head"], "step": name,
                    "actor": who.name, "time": int(self.clock())})
                head = sha256(body.encode())
                row.update(events=last + 1, head=head)
                # Not "INSERT OR REPLACE": that deletes the row first, and with it all events and files.
                self.write(f"INSERT INTO run ({', '.join(row)}) VALUES ({', '.join('?' * len(row))}) "
                           f"ON CONFLICT DO UPDATE SET {', '.join(f'{name} = excluded.{name}' for name in row)}",
                           tuple(row.values()))
                if file:
                    self.write("INSERT INTO file VALUES (?, ?, ?, ?, ?, ?)", (*key, *file))
                self.write("INSERT INTO event VALUES (?, ?, ?, ?, ?)", (*key, last + 1, body))
        except Refused as refusal:
            # After an unclear error the row decides whether the step happened.
            if refusal.code != "AUDIT_UNAVAILABLE" or not head or (self.row(who, run) or {}).get("head") != head:
                raise

    # Files

    @contextlib.contextmanager
    def file(self, who, run, kind, content):
        """Write a file that no row names yet. The step inside the "with" adds the row."""
        if kind not in KINDS:
            raise Refused("RETENTION_UNCONFIGURED")
        # The name is new each time, so two steps at once can't overwrite or delete each other's file.
        path = self.place / "files" / folder(who, run) / secrets.token_hex(16)
        with self.guard:
            self.writing.add(path)
        try:
            try:
                path.parent.mkdir(exist_ok=True)
                with open(path, "xb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                sync(path.parent)
                sync(path.parent.parent)
            except OSError:
                raise Refused("AUDIT_UNAVAILABLE") from None
            yield kind, path.name, sha256(content)
        finally:
            with self.guard, contextlib.suppress(OSError, Refused):
                self.writing.discard(path)
                self.sweep(path.parent)

    def sweep(self, directory):
        """Delete every file that no row names, or whose run has expired."""
        named = {row["name"] for row in self.query(
            "SELECT name FROM file JOIN run USING (tenant, project, run) WHERE content = 'kept'")}
        # List the directory only once: a step may create its file at any moment.
        for path in list(directory.iterdir()):
            if path.name not in named and path not in self.writing:
                path.unlink()
        sync(directory)
        if not any(directory.iterdir()) and not any(path.parent == directory for path in self.writing):
            directory.rmdir()
            sync(directory.parent)

    def load(self, who, run, kind, files):
        for found, name, digest in files:
            if found == kind:
                with contextlib.suppress(OSError):
                    content = (self.place / "files" / folder(who, run) / name).read_bytes()
                    if sha256(content) == digest:
                        return content
        raise Refused("EVIDENCE_IDENTITY_MISMATCH")

    # Steps of a run

    def admit(self, who, run, content, obligations, reserved):
        space = os.statvfs(self.place)
        if space.f_bavail * space.f_frsize < self.minimum_free:
            raise Refused("AUDIT_UNAVAILABLE")
        with self.file(who, run, "input", content) as file:
            self.step(who, run, "admitted", (None,), lambda row: row.update(
                state="prepared", policy=self.policy, obligations=obligations, reserved=reserved, used=0,
                admitted=int(self.clock())), file)

    def dispatch(self, who, run):
        """Start the container of the worker, or that of the verifier."""
        def change(row):
            if row["container"] or row["results"]:
                raise Refused("state")
            role = "worker" if row["state"] == "prepared" else "verifier"
            row.update(state="running" if role == "worker" else "verifying",
                       container=container(who, run, role))

        # The guard covers both: otherwise a stop in between finds no container, and then one starts.
        with self.guard:
            self.step(who, run, "dispatched", ("prepared", "verifying"), change)
            self.containers.create(self.row(who, run)["container"])

    def worked(self, who, run, candidate, spent):
        """Only after the cleanup has been confirmed."""
        with self.file(who, run, "candidate", candidate) as file:
            self.step(who, run, "worked", ("running",), lambda row: row.update(
                state="verifying", container=None, used=row["used"] + spent), file)

    def verified(self, who, run, observations, results, spent):
        """Only after the cleanup has been confirmed. There is one result for each obligation."""
        def change(row):
            if not row["container"]:
                raise Refused("state")
            if len(results) != row["obligations"] or not set(results) <= {"pass", "fail"}:
                raise Refused("EVIDENCE_IDENTITY_MISMATCH")
            row.update(container=None, results=text(results), used=row["used"] + spent)

        with self.file(who, run, "observations", observations) as file:
            self.step(who, run, "verified", ("verifying",), change, file)
        if "fail" in results:
            self.stop(who, run, "REJECTED")

    def accept(self, who, run, approved):
        def change(row):
            files = self.file_rows(who, run)
            if row["container"] or not row["results"]:
                raise Refused("state")
            if self.clock() >= row["admitted"] + APPROVAL_DAYS * DAY:
                raise Refused("expired")
            if row["used"] > row["reserved"]:
                raise Refused("BUDGET_EXHAUSTED")
            if (row["policy"], binding(row, files)) != (self.policy, approved):
                raise Refused("EVIDENCE_IDENTITY_MISMATCH")
            if set(json.loads(row["results"])) != {"pass"}:
                raise Refused("state")
            for kind, _, _ in files:
                self.load(who, run, kind, files)
            row.update(state="accepted", approver=who.name)

        self.step(who, run, "accepted", ("verifying",), change)

    def stop(self, who, run, reason, spent=None):
        """Cancel, revoke, reject or exhaust. The containers are stopped whatever the database says."""
        if reason not in REASONS:
            raise Refused("reason")
        problem = None
        with self.guard:
            try:
                self.step(who, run, "stopping", ACTIVE, lambda row: row.update(state="stopping", reason=reason))
            except Refused as refusal:
                problem = refusal
                if refusal.code in ("AUDIT_UNAVAILABLE", "RECOVERY_BLOCKED"):
                    self.doomed.add((who.tenant, who.project, run))
            clean = all([self.containers.stop(container(who, run, role)) for role in ("worker", "verifier")])
            if problem:
                raise problem
            self.end(who, run, reason if clean else "CLEANUP_UNCONFIRMED", spent, clean)

    def end(self, who, run, reason, spent=None, clean=True):
        def change(row):
            if row["container"] and spent is None:
                row["used"] = row["reserved"]
            else:
                row["used"] += spent or 0
            row.update(state=REASONS[reason], reason=reason, container=None if clean else row["container"])

        self.step(who, run, "ended", ACTIVE, change)

    # What a caller may see

    def list(self, who):
        found = self.query("SELECT * FROM run WHERE tenant = ? AND project = ? ORDER BY run", who[:2])
        return [row["run"] for row in found if self.is_visible(row)]

    def is_visible(self, row):
        return row is not None and (row["ended"] is None or self.clock() < row["ended"] + AUDIT_DAYS * DAY)

    def visible(self, who, run, decision=True):
        row = self.row(who, run)
        if not self.is_visible(row):
            raise Refused("PERMISSION_DENIED")  # The same answer whether it exists or not.
        if decision and not self.sound(who, run, row):
            raise Refused("RECOVERY_BLOCKED")
        return row

    def status(self, who, run):
        with self.guard:
            row, files = self.visible(who, run), self.file_rows(who, run)
            return row | {"files": [file[0] for file in files], "binding": binding(row, files)}

    def audit(self, who, run):
        with self.guard:
            row = self.visible(who, run, decision=False)
            events = [parse(event["body"]) for event in self.rows("event", who, run, "number")]
            return events, self.sound(who, run, row)

    def read(self, who, run, kind):
        with self.guard:
            row = self.visible(who, run)
            if row["content"] != "kept" or row["ended"] and self.clock() >= row["ended"] + CONTENT_DAYS * DAY:
                raise Refused("expired")
            return self.load(who, run, kind, self.file_rows(who, run))

    # Deletion and start

    def delete(self, who):
        """A user deletes the content of the project. The answer names what stays."""
        receipt = {}
        for run in self.list(who):
            with self.guard:  # Otherwise the run can be accepted between the check and the stop.
                if self.row(who, run)["ended"] is None:
                    self.stop(who, run, "CANCELLED")
                self.expire(who, run)
                row = self.row(who, run)
            receipt[run] = {"content": row["content"], "stays": "audit metadata",
                            "readers": "members of the project", "until": row["ended"] + AUDIT_DAYS * DAY}
        return receipt

    def expire(self, who, run):
        with self.guard:
            if self.row(who, run)["content"] == "kept":
                self.step(who, run, "expired", TERMINAL, lambda row: row.update(content="expired"))
            directory = self.place / "files" / folder(who, run)
            if directory.exists():
                self.sweep(directory)
            if self.row(who, run)["content"] == "expired" and not directory.exists():
                self.step(who, run, "deleted", TERMINAL, lambda row: row.update(content="deleted"))

    def everything(self):
        rows = self.query("SELECT * FROM run")
        return [(Caller(row["tenant"], row["project"], "core"), row["run"], row) for row in rows]

    def tidy(self):
        """Once a day and at every start."""
        with self.guard:
            now = self.clock()
            for who, run, row in self.everything():
                if row["state"] in ACTIVE and row["results"] and now >= row["admitted"] + APPROVAL_DAYS * DAY:
                    self.end(who, run, "APPROVAL_EXPIRED")
                if row["ended"] and (row["content"] == "expired" or now >= row["ended"] + CONTENT_DAYS * DAY):
                    self.expire(who, run)
                if row["ended"] and now >= row["ended"] + AUDIT_DAYS * DAY:
                    with self.transaction():
                        self.write(f"DELETE FROM run WHERE {KEY}", (who.tenant, who.project, run))
            for directory in (self.place / "files").iterdir():
                self.sweep(directory)

    def recover(self, left):
        """End what was interrupted. "left" names the containers that couldn't be stopped."""
        for who, run, row in self.everything():
            clean = row["container"] not in left
            if row["ended"] is not None:
                continue
            waiting = row["state"] == "verifying" and row["results"] and "fail" not in row["results"]
            if not waiting or not self.sound(who, run, row):
                reason = "ACCOUNTING_UNKNOWN" if row["container"] else "INTERRUPTED"
                self.end(who, run, reason if clean else "CLEANUP_UNCONFIRMED", clean=clean)
        self.tidy()
