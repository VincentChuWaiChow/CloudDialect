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
import re
import secrets
import sqlite3
import stat
import threading
import time

DAY = 86400
CONTENT_DAYS, AUDIT_DAYS, APPROVAL_DAYS = 30, 180, 30
# Proposals. While the core runs, its clock may differ this much from the time that has passed. At a start
# it may be this much behind the last pass, or so many days ahead, because the program was off.
CLOCK_HOURS, OFF_DAYS = 1, 7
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
# Refusals that the audit of the run records. Lost races ("state") aren't among them.
DENIALS = ("EVIDENCE_IDENTITY_MISMATCH", "BUDGET_EXHAUSTED", "ACCOUNTING_UNKNOWN", "CLEANUP_UNCONFIRMED", "expired")
ENDING = ("stopping", "ended", "expired", "deleted")  # Steps that are possible in every condition of a run.
ACTIVE = ("prepared", "running", "verifying", "stopping")
TERMINAL = ("accepted", "rejected", "blocked", "cancelled")
SETTINGS = {"journal_mode": "DELETE", "synchronous": "EXTRA", "foreign_keys": "ON", "secure_delete": "ON"}
SCHEMA = """
CREATE TABLE store (
    one INTEGER PRIMARY KEY CHECK (one = 1), id TEXT NOT NULL, runs INTEGER NOT NULL, seen INTEGER NOT NULL,
    open INTEGER NOT NULL CHECK (open IN (0, 1))) STRICT;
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
    tenant TEXT, project TEXT, run TEXT, number INTEGER CHECK (number BETWEEN 1 AND 1000000000), body TEXT NOT NULL,
    PRIMARY KEY (tenant, project, run, number),
    FOREIGN KEY (tenant, project, run) REFERENCES run ON DELETE CASCADE) STRICT;
"""
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK  # Otherwise a FIFO would wait for a writer.
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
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
    except (ValueError, RecursionError):
        value = None
    return value if isinstance(value, dict) else {}


def folder(who, run):
    return sha256(text([who.tenant, who.project, run]).encode())


def amount(value):
    return type(value) is int and 0 <= value < 2**53


def binding(row, files):
    """What an approval is for: the policy, the results and every file of the run."""
    return sha256(text([row["policy"], row["obligations"], row["results"], files]).encode())


def sync(directory):
    with opened(directory) as handle:
        os.fsync(handle)


@contextlib.contextmanager
def opened(name, flags=DIRECTORY, inside=None):
    """Never follows a link in the last part of the name. With "inside", that is the only part."""
    handle = os.open(name, flags, 0o600, dir_fd=inside)
    try:
        yield handle
    finally:
        os.close(handle)


def names(handle):
    return os.listdir(handle)


def is_file(name, inside):
    return stat.S_ISREG(os.stat(name, dir_fd=inside, follow_symlinks=False).st_mode)


def create(place, now=None):
    """The operator does this once. The core never creates a database by itself."""
    place = place.parent.resolve() / place.name
    place.mkdir(mode=0o700)
    (place / "files").mkdir(mode=0o700)
    name = secrets.token_hex(8)
    with contextlib.closing(sqlite3.connect(place / "db")) as db:
        db.execute("PRAGMA synchronous = EXTRA")
        db.executescript(f"BEGIN; {SCHEMA} INSERT INTO store VALUES "
                         f"(1, '{name}', 0, {int(time.time() if now is None else now)}, 0); COMMIT")
    sync(place)
    # This file comes last: without it no coordinator starts.
    identify(place, name)
    sync(place)
    sync(place.parent)


def identify(place, name):
    """The name of the store and the directory that it was created in. A copy has another inode."""
    with opened(place / "id", os.O_WRONLY | os.O_CREAT | os.O_EXCL) as handle:
        os.write(handle, f"{name} {place.stat().st_ino}".encode())
        os.fsync(handle)


def enter(place):
    """Lock the directory itself, because a file in it could be replaced. Returns its handle and its name."""
    try:
        handle = os.open(place.resolve(), DIRECTORY)
    except OSError:
        raise Refused("RECOVERY_BLOCKED") from None
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with opened("id", FILE, handle) as file:
            found = re.fullmatch(rb"([0-9a-f]{16}) ([0-9]+)", os.read(file, 100))
        if not found or int(found[2]) != os.fstat(handle).st_ino:
            raise Refused("RECOVERY_BLOCKED")
        return handle, found[1].decode()
    except BaseException as error:
        os.close(handle)
        if isinstance(error, BlockingIOError):
            raise Refused("locked") from None
        if isinstance(error, OSError):
            raise Refused("RECOVERY_BLOCKED") from None
        raise


def database(place, handle, name):
    """Open the database only if it is an ordinary file, belongs to this store and has exactly our tables."""
    try:
        found = os.fstat(handle)
        if found.st_uid != os.geteuid() or found.st_mode & 0o077:
            raise Refused("RECOVERY_BLOCKED")
        for file in {"db", "db-journal", "db-wal", "db-shm"} & set(names(handle)) | {"db"}:
            if not is_file(file, handle) or os.stat(file, dir_fd=handle).st_nlink != 1:
                raise Refused("RECOVERY_BLOCKED")
    except OSError:
        raise Refused("RECOVERY_BLOCKED") from None
    db = None
    try:
        db = sqlite3.connect((place.resolve() / "db").as_uri() + "?mode=rw", uri=True, isolation_level=None,
                             check_same_thread=False)
        for setting, value in SETTINGS.items():
            db.execute(f"PRAGMA {setting} = {value}")
        tables = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        with contextlib.closing(sqlite3.connect(":memory:")) as ours:
            ours.executescript(SCHEMA)
            if db.execute(tables).fetchall() != ours.execute(tables).fetchall():
                raise Refused("RECOVERY_BLOCKED")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise Refused("RECOVERY_BLOCKED")
        if db.execute("SELECT id FROM store").fetchall() != [(name,)]:
            raise Refused("RECOVERY_BLOCKED")
        db.row_factory = sqlite3.Row
        return db
    except BaseException as error:
        if db:
            db.close()
        if isinstance(error, sqlite3.Error):
            raise Refused("RECOVERY_BLOCKED") from None
        raise


def confirm_time(place, now=None):
    """The operator says that the clock is right, after a change that the core didn't accept."""
    handle, name = enter(place)
    try:
        with contextlib.closing(database(place, handle, name)) as db:
            db.execute("UPDATE store SET seen = ?", (int(time.time() if now is None else now),))
    finally:
        os.close(handle)


def time_passed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)  # Also while the machine sleeps.


class Store:
    def __init__(self, place, containers, clock=time.time, elapsed=time_passed, policy="policy 1", minimum_free=0,
                 limits=(CLOCK_HOURS * 3600, OFF_DAYS * DAY)):
        self.place, self.containers, self.clock, self.elapsed = Path(place), containers, clock, elapsed
        self.policy, self.minimum_free, self.limits = policy, minimum_free, limits
        self.guard = threading.RLock()
        self.writing = set()  # Files of steps that are still going on.
        self.doomed = {}  # Runs, or whole projects, to stop as long as "stopping" isn't written, with the reason and the use.
        self.deleting = []  # Projects that are being deleted, once for each deletion.
        self.ready = self.closing = False  # Has the start written that the store is open? Is it being closed?
        self.halted = set()  # Containers that a pass stopped, although their runs were active.
        self.unexpected = set()  # What the last pass found in "files" and didn't touch.
        self.db = self.files = self.handle = None
        try:
            self.handle, self.id = enter(self.place)
            left = self.left_over()
            self.connect()
            self.recover(left)
        except BaseException as error:
            self.close()
            if isinstance(error, Refused) and error.code == "RECOVERY_BLOCKED":
                # If its name is missing or wrong, the core can't tell which ones are its own.
                error.containers = None  # Nobody knows.
                with contextlib.suppress(Refused):
                    error.containers = sorted(name for name in self.running() if name.startswith("clouddialect-"))
            raise

    def close(self):
        with self.guard:
            self.closing = True  # First, so each order either is in "doomed" in time or hears that it came too late.
            try:
                if self.ready:
                    self.ready = False
                    self.mark_open(self.order_left)
            except Refused:  # The mark stays, so the next start takes it for a crash.
                pass
            finally:
                if self.db:
                    self.db.close()
                for handle in (self.files, self.handle):
                    if handle is not None:
                        os.close(handle)
                self.files = self.handle = None

    def mark_open(self, still):
        """As long as the mark is there, an order to stop may exist that couldn't be written."""
        with self.transaction():  # Ask only now: getting the lock can take a while, and an order may arrive.
            self.write("UPDATE store SET open = ?", (int(still()),))

    def ordered(self, who, run):
        """Is there an order to stop this run? A deletion that fails enters "doomed" before it leaves "deleting"."""
        project = (who.tenant, who.project)
        return project in self.deleting or project in self.doomed or (
            run is not None and (*project, run) in self.doomed)

    def order_left(self):
        """Is there an order to stop, not yet written, for a run that hasn't ended?"""
        if not self.deleting and not self.doomed:  # In this order, as in "ordered".
            return False
        self.count()  # A run that is missing may come back.
        for who, run, row in self.everything():
            sound = self.sound(who, run, row)
            # A changed run may be the one that an order means, under another name.
            if not self.has_ended(who, run, row) and not (
                    sound and (row["state"] == "stopping" or not self.ordered(who, run))):
                return True
        return False

    def has_ended(self, who, run, row):
        """What a changed row says is no proof."""
        return row["ended"] is not None and (self.sound(who, run, row) or self.marked(who, run, row))

    # Containers

    def name(self, who, run, role):
        return f"clouddialect-{self.id}-{folder(who, run)[:32]}-{role}"

    def running(self):
        """The containers that exist. Anything but a list of names is no answer."""
        try:
            found = self.containers.running()
        except Exception:
            found = None
        if type(found) is not list or not all(type(name) is str and re.fullmatch("[^/]+", name) for name in found):
            raise Refused("CLEANUP_UNCONFIRMED")
        return set(found)

    def halt(self, name):
        if self.handle is None:  # Without the lock they may belong to another coordinator.
            return None
        with contextlib.suppress(Exception):  # Whether it worked is asked afterwards.
            return self.containers.stop(name)

    def left_over(self, used=()):
        """Stop every container of this store that no active run uses. Needs no database."""
        for name in self.running():
            if name.startswith(f"clouddialect-{self.id}-") and name not in used:
                self.halt(name)
        return self.running()

    def halt_all(self):
        """The clock or the database can't be trusted. The runs lose their containers, so their results are partial."""
        try:
            found = {name for name in self.running() if name.startswith(f"clouddialect-{self.id}-")}
        except Refused:
            found = set()
            with contextlib.suppress(Refused):
                # Not the names in the rows: those of a changed run may belong to somebody else.
                found = set().union(*(self.both(who, run) for who, run, _ in self.everything()))
        self.halt_active(found)

    def halt_active(self, found):
        self.halted |= found
        for name in found:
            self.halt(name)

    def both(self, who, run):
        return {self.name(who, run, role) for role in ("worker", "verifier")}

    def gone(self, who, run):
        """Only a list without both containers of the run confirms the cleanup. No answer doesn't."""
        try:
            return not self.both(who, run) & self.running()
        except Refused:
            return False

    def confirm_cleanup(self, who, run):
        if not self.gone(who, run):
            raise Refused("CLEANUP_UNCONFIRMED")

    # Database

    def connect(self):
        self.db = database(self.place, self.handle, self.id)
        try:
            self.files = os.open("files", DIRECTORY, dir_fd=self.handle)
        except OSError:
            raise Refused("RECOVERY_BLOCKED") from None
        self.count()
        self.seen = self.query("SELECT seen FROM store")[0]["seen"]
        self.started = now, _ = self.clocks()
        error, off = self.limits
        if not -error <= now - self.seen <= off:
            raise Refused("CLOCK_UNCONFIRMED")
        self.now()

    def count(self):
        """A run that is missing or too many, or a row without its run. The chain of a run can't show that."""
        found = self.query("SELECT (SELECT runs FROM store) AS noted, (SELECT count(*) FROM run) AS found")[0]
        if found["noted"] != found["found"] or self.query("PRAGMA foreign_key_check"):
            raise Refused("RECOVERY_BLOCKED")

    def clocks(self):
        try:
            return int(self.clock()), int(self.elapsed())
        except Exception:
            raise Refused("CLOCK_UNCONFIRMED") from None

    def now(self):
        """The time for dates and refusals. It never goes back. Deleting needs "actual", the clock itself."""
        with self.guard:
            try:
                now, passed = self.clocks()
                if abs((now - self.started[0]) - (passed - self.started[1])) > self.limits[0]:
                    raise Refused("CLOCK_UNCONFIRMED")
            except Refused:  # Whoever asked: nobody can say how long the containers have been running.
                self.halt_all()
                raise
            self.actual, self.seen = now, max(self.seen, now)
            return self.seen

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
                if not isinstance(error, (sqlite3.Error, OverflowError)):
                    raise
                code = getattr(error, "sqlite_errorcode", 0) & 0xFF
                # Only damaged rows lead to a number that is too large, or that the tables don't allow.
                damaged = isinstance(error, OverflowError) or code in (
                    sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CONSTRAINT)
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
        """Is the chain complete, do the rows say what its last event says, and is no date in the future?"""
        if max(row["admitted"], row["ended"] or 0) > self.seen:
            return False
        events, previous, body = self.rows("event", who, run, "number"), "", {}
        for number, event in enumerate(events, 1):
            body = parse(event["body"])
            if (event["number"], body.get("number"), body.get("previous")) != (number, number, previous):
                return False
            previous = sha256(event["body"].encode())
        now = self.snapshot(row, self.file_rows(who, run))
        return (len(events), previous) == (row["events"], row["head"]) and now.items() <= body.items()

    def marked(self, who, run, row):
        """Has the change of this run been found and noted, and nothing changed since then?"""
        last = next(iter(self.rows("event", who, run, "number DESC")), None)
        body = parse(last["body"]) if last else {}
        now = self.snapshot(row, self.file_rows(who, run))
        return ((row["ended"] or 0) <= self.seen and body.get("previous") == "broken" and now.items() <= body.items()
                and (last["number"], sha256(last["body"].encode())) == (row["events"], row["head"]))

    def step(self, who, run, name, expects, change, files=(), note=None):
        with self.guard:
            try:
                self.write_step(who, run, name, expects, change, files, note)
            except Refused as refusal:
                if refusal.code == "RECOVERY_BLOCKED" and name not in ENDING:  # Note it, or somebody could put the rows back.
                    with contextlib.suppress(Refused):
                        self.find_change(who, run)
                if refusal.code in DENIALS:
                    with contextlib.suppress(Refused):  # It is refused, whether this can be written or not.
                        self.note_refusal(who, run, {"step": name, "code": refusal.code})
                raise

    def note_refusal(self, who, run, note):
        """Once for each caller and reason until the next step. Otherwise repeating an order fills the disk."""
        for event in self.rows("event", who, run, "number DESC"):
            body = parse(event["body"])
            if body.get("step") != "refused":
                break
            if (body.get("note"), body.get("actor")) == (note, who.name):
                return
        self.write_step(who, run, "refused", ACTIVE, lambda row: None, note=note)

    def write_step(self, who, run, name, expects, change, files=(), note=None):
        """One transaction: the row in its new state, new files and the event, or nothing at all."""
        key, head = (who.tenant, who.project, run), None
        ending = name in ENDING
        try:
            now = self.now()
            if not ending:
                self.count()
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
                # The state of a broken run means nothing. If it hasn't ended, it ends now. If it has, its end
                # is noted again, because the old date means nothing either.
                if row["state"] not in expects and not (broken and (row["ended"] is None or name == "ended")):
                    raise Refused("state")
                if row["container"] in self.halted and not ending and name != "refused":
                    raise Refused("ACCOUNTING_UNKNOWN")
                if name in ("dispatched", "worked", "verified", "accepted") and now >= self.approval_until(row):
                    raise Refused("expired")
                used = row["used"] if row["events"] else 0
                change(row)
                if not broken and row["used"] < used:
                    raise Refused("ACCOUNTING_UNKNOWN")
                if broken and name in ("stopping", "ended"):
                    # Its numbers mean nothing either: charge the largest that any row or event names, and all of
                    # its content is still there until the core has looked.
                    known = [row] + [parse(event["body"]).get("run") for event in self.rows("event", who, run)]
                    known = [[old.get(field) for old in known if isinstance(old, dict) and amount(old.get(field))]
                             for field in ("reserved", "used")]
                    row["reserved"] = max(known[0], default=0)
                    row["used"] = max(known[1] + [row["reserved"]])
                    row.update(reason="RECOVERY_BLOCKED", content="kept")
                    row["state"] = "blocked" if name == "ended" else row["state"]
                if name in ("accepted", "ended"):
                    row["ended"] = now
                every = sorted(self.file_rows(who, run) + [list(file) for file in files])
                last = max([event["number"] for event in self.rows("event", who, run)], default=0)
                # A broken chain is never continued. Otherwise this event would make the changed rows valid.
                body = text(self.snapshot(row, every) | ({"note": note} if note else {}) | {
                    "number": last + 1, "previous": "broken" if broken else row["head"], "step": name,
                    "actor": who.name, "time": now})
                head = sha256(body.encode())
                row.update(events=last + 1, head=head)
                # Not "INSERT OR REPLACE": that deletes the row first, and with it all events and files.
                self.write(f"INSERT INTO run ({', '.join(row)}) VALUES ({', '.join('?' * len(row))}) "
                           f"ON CONFLICT DO UPDATE SET {', '.join(f'{name} = excluded.{name}' for name in row)}",
                           tuple(row.values()))
                self.write("UPDATE store SET runs = runs + ?, seen = max(seen, ?)", (int(name == "admitted"), now))
                for file in files:
                    self.write("INSERT INTO file VALUES (?, ?, ?, ?, ?, ?)", (*key, *file))
                self.write("INSERT INTO event VALUES (?, ?, ?, ?, ?)", (*key, last + 1, body))
                # An order to stop a run that didn't exist means nothing. One to delete its project does.
                if not ending and self.ordered(who, None if name == "admitted" else run):  # Last, because an order may have arrived meanwhile.
                    raise Refused("AUDIT_UNAVAILABLE")
        except Refused as refusal:
            # After an unclear error the row decides whether the step happened.
            if refusal.code != "AUDIT_UNAVAILABLE" or not head or (self.row(who, run) or {}).get("head") != head:
                raise
        if name == "admitted":  # Only now: without the admission it may be an order for a run that was renamed.
            self.doomed.pop(key, None)

    # Files

    @contextlib.contextmanager
    def file(self, who, run, kind, content):
        """Write a file that no row names yet. The step inside the "with" adds the row."""
        if kind not in KINDS:
            raise Refused("RETENTION_UNCONFIGURED")
        # The name is new each time, so two steps at once can't overwrite or delete each other's file.
        directory, name = folder(who, run), secrets.token_hex(16)
        with self.guard:
            if self.files is None:  # Closed. Without this handle the names would mean the current directory.
                raise Refused("RECOVERY_BLOCKED")
            try:
                files = os.dup(self.files)  # Stays valid if the store is closed in the meantime.
            except OSError:
                raise Refused("AUDIT_UNAVAILABLE") from None
            self.writing.add((directory, name))
        try:
            try:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(directory, 0o700, dir_fd=files)
                with opened(directory, inside=files) as inside:
                    with opened(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, inside) as handle:
                        with open(handle, "wb", closefd=False) as stream:
                            stream.write(content)
                        os.fsync(handle)
                    os.fsync(inside)
                os.fsync(files)
            except OSError:
                raise Refused("AUDIT_UNAVAILABLE") from None
            yield kind, name, sha256(content)
        finally:
            os.close(files)
            with self.guard, contextlib.suppress(OSError, Refused):
                self.writing.discard((directory, name))
                if not self.query("SELECT 1 FROM file JOIN run USING (tenant, project, run) "
                                  "WHERE name = ? AND content = 'kept'", (name,)):
                    # Only this file. Whatever else is there is the business of the pass.
                    with opened(directory, inside=self.files) as inside:
                        with contextlib.suppress(FileNotFoundError):
                            os.unlink(name, dir_fd=inside)
                        os.fsync(inside)
                    self.remove_empty(directory)

    @contextlib.contextmanager
    def written(self, who, run, contents):
        self.now()
        # Nobody would delete the files that a crash leaves for a run that doesn't exist, or soon won't.
        if "input" not in contents:
            with self.guard:
                row = self.row(who, run)
                if row is None:
                    raise Refused("PERMISSION_DENIED")
                if row["ended"] is not None:
                    sound = self.sound(who, run, row)
                    self.find_change(who, run)
                    raise Refused("state" if sound else "RECOVERY_BLOCKED")
        with contextlib.ExitStack() as stack:
            yield [stack.enter_context(self.file(who, run, kind, content)) for kind, content in contents.items()]

    def remove_empty(self, directory):
        """Is it gone?"""
        gone = False
        if not any(path[0] == directory for path in self.writing):
            try:
                os.rmdir(directory, dir_fd=self.files)
                gone = True
            except FileNotFoundError:
                gone = True
            except OSError:  # Something is in it.
                pass
        os.fsync(self.files)
        return gone

    def clear(self, directory, keep=()):
        """Delete the files of the core in this directory. Is nothing left?

        Anything that can't be from the core is neither followed nor deleted, only noted.
        """
        try:
            with opened(directory, inside=self.files) as inside:
                # List the directory only once: a step may create its file at any moment.
                for name in names(inside):
                    with contextlib.suppress(FileNotFoundError):  # Somebody moves files.
                        if not re.fullmatch("[0-9a-f]{32}", name) or not is_file(name, inside):
                            self.unexpected.add(f"{directory}/{name}")
                        elif name not in keep and (directory, name) not in self.writing:
                            os.unlink(name, dir_fd=inside)
                os.fsync(inside)
        except FileNotFoundError:
            pass
        return self.remove_empty(directory)  # Whatever the list said: only this shows that nothing is left.

    def sweep(self, directory, owners):
        """Files that no row names. A changed run keeps all of its files until its period has ended."""
        if directory in owners:
            who, run = owners[directory]
            row = self.row(who, run)
            if row and self.sound(who, run, row):
                self.clear(directory, [name for _, name, _ in self.file_rows(who, run)] if row["content"] == "kept" else ())
            return
        if not re.fullmatch("[0-9a-f]{64}", directory):
            raise NotADirectoryError
        with opened(directory, inside=self.files) as inside:
            found = [name for name in names(inside) if (directory, name) not in self.writing]
        # A crash during an admission leaves one file. More of them come from somewhere else.
        if len(found) > 1:
            self.unexpected.add(directory)
        else:
            self.clear(directory)

    def load(self, who, run, kind, files):
        for found, name, digest in files:
            if found == kind:
                with contextlib.suppress(OSError), opened(folder(who, run), inside=self.files) as inside:
                    with opened(name, FILE, inside) as handle:
                        if stat.S_ISREG(os.fstat(handle).st_mode):
                            with open(handle, "rb", closefd=False) as stream:
                                content = stream.read()
                            if sha256(content) == digest:
                                return content
        raise Refused("EVIDENCE_IDENTITY_MISMATCH")

    # Steps of a run

    def admit(self, who, run, content, obligations, reserved):
        space = os.statvfs(self.place)
        if space.f_bavail * space.f_frsize < self.minimum_free:
            raise Refused("AUDIT_UNAVAILABLE")
        if not amount(reserved) or not reserved:
            raise Refused("BUDGET_UNCONFIGURED")
        # One admission at a time, so that a crash never leaves two files of a run that doesn't exist.
        with self.guard, self.written(who, run, {"input": content}) as files:
            now = self.now()
            self.step(who, run, "admitted", (None,), lambda row: row.update(
                state="prepared", policy=self.policy, obligations=obligations, reserved=reserved, used=0,
                admitted=now), files)

    def dispatch(self, who, run):
        """Start the container of the worker, or that of the verifier."""
        def change(row):
            if row["container"] or row["results"]:
                raise Refused("state")
            if row["used"] >= row["reserved"]:  # Nothing is left that a container could use.
                raise Refused("BUDGET_EXHAUSTED")
            role = "worker" if row["state"] == "prepared" else "verifier"
            row.update(state="running" if role == "worker" else "verifying",
                       container=self.name(who, run, role))

        # The guard covers both: otherwise a stop in between finds no container, and then one starts.
        with self.guard:
            self.step(who, run, "dispatched", ("prepared", "verifying"), change)
            try:
                container = self.row(who, run)["container"]
                self.halted.discard(container)  # This one is new.
                self.containers.create(container)
            except Exception:  # It may run all the same.
                self.stop(who, run, "ACCOUNTING_UNKNOWN")
                raise Refused("ISOLATION_UNAVAILABLE") from None

    def finished(self, who, run, row, spent):
        """A container has ended: it is gone, and what it used is added."""
        self.confirm_cleanup(who, run)
        row.update(container=None, used=row["used"] + spent)

    def check_use(self, who, run, spent, name, expects):
        """A wrong use ends the run before anything else is looked at. No second report may replace it."""
        def refuse(row):
            raise Refused("ACCOUNTING_UNKNOWN" if row["container"] else "state")

        if amount(spent):
            return
        with self.guard:
            try:
                self.step(who, run, name, expects, refuse)
            except Refused as refusal:
                if refusal.code not in ("state", "PERMISSION_DENIED", "expired"):
                    due = True  # If even the row can't be read, the run is ended to be safe.
                    with contextlib.suppress(Refused):  # Without a container there is nothing to report.
                        row = self.row(who, run)
                        due = row and row["container"] and row["state"] in expects
                    if due:
                        with contextlib.suppress(Refused):  # If it can't be written, the run is doomed.
                            self.stop(who, run, "ACCOUNTING_UNKNOWN")
                raise

    def complete(self, who, run, *step):
        with self.guard:
            try:
                self.step(who, run, *step)
            except Refused as refusal:
                if refusal.code == "ACCOUNTING_UNKNOWN":  # The pass has stopped the container.
                    self.stop(who, run, "ACCOUNTING_UNKNOWN")
                raise

    def worked(self, who, run, candidate, spent):
        def change(row):
            self.finished(who, run, row, spent)
            row["state"] = "verifying"

        self.check_use(who, run, spent, "worked", ("running",))
        with self.written(who, run, {"candidate": candidate}) as files:
            self.complete(who, run, "worked", ("running",), change, files)

    def verified(self, who, run, observations, results, spent, evidence, verification):
        """There is one result for each obligation. The three documents belong to one step."""
        def change(row):
            if not row["container"]:
                raise Refused("state")
            if len(results) != row["obligations"] or not set(results) <= {"pass", "fail"}:
                raise Refused("EVIDENCE_IDENTITY_MISMATCH")
            self.finished(who, run, row, spent)
            row["results"] = text(results)

        documents = {"observations": observations, "evidence": evidence, "verification": verification}
        self.check_use(who, run, spent, "verified", ("verifying",))
        with self.written(who, run, documents) as files:
            self.complete(who, run, "verified", ("verifying",), change, files)
        if "fail" in results:
            self.stop(who, run, "REJECTED")

    def accept(self, who, run, approved):
        def change(row):
            files = self.file_rows(who, run)
            if row["container"] or not row["results"]:
                raise Refused("state")
            self.confirm_cleanup(who, run)
            if row["used"] > row["reserved"]:
                raise Refused("BUDGET_EXHAUSTED")
            if (row["policy"], binding(row, files)) != (self.policy, approved):
                raise Refused("EVIDENCE_IDENTITY_MISMATCH")
            if set(json.loads(row["results"])) != {"pass"}:
                raise Refused("state")
            if [kind for kind, _, _ in files] != sorted(KINDS):
                raise Refused("EVIDENCE_IDENTITY_MISMATCH")
            for kind, _, _ in files:
                self.load(who, run, kind, files)
            row.update(state="accepted", approver=who.name)

        self.step(who, run, "accepted", ("verifying",), change)

    def stop(self, who, run, reason, spent=None):
        """Cancel, revoke, reject or exhaust. The containers are stopped whatever the database says."""
        if reason not in REASONS:
            raise Refused("reason")
        problem, key = None, (who.tenant, who.project, run)
        self.doomed[key] = reason, spent  # Before all that can wait or fail: whoever closes the store has to know.
        for name in self.both(who, run):  # At once, whatever else is going on.
            self.halt(name)
        if self.closing:
            raise Refused("closed")
        with self.guard:
            self.doomed[key] = reason, spent  # Again: an admission or another order may have removed it in the meantime.
            try:
                self.step(who, run, "stopping", ACTIVE, lambda row: row.update(state="stopping", reason=reason))
                self.doomed.pop(key, None)
            except Refused as refusal:
                problem = refusal  # Whatever it says, the order is kept: the row may have been changed.
                if refusal.code == "state":
                    with contextlib.suppress(Refused):
                        self.find_change(who, run)
            for name in self.both(who, run):  # Again, because one may have started in between.
                self.halt(name)
            clean = self.gone(who, run)
            if problem:
                raise problem
            self.end(who, run, reason if clean else "CLEANUP_UNCONFIRMED", spent, clean)

    def end(self, who, run, reason, spent=None, clean=True):
        def change(row):
            known = amount(spent) and row["container"] not in self.halted
            if amount(spent):
                row["used"] += spent
            # Unknown use, also that of a container that may still run, is the whole reservation.
            if not clean or not known and (row["container"] or spent is not None):
                row["used"] = max(row["used"], row["reserved"])
            row.update(state=REASONS[reason], reason=reason, container=None if clean else row["container"])

        self.step(who, run, "ended", ACTIVE, change)

    # What a caller may see

    def approval_until(self, row):
        return row["admitted"] + APPROVAL_DAYS * DAY

    def content_until(self, row, sound=True):
        """An end that comes late, because the program was off, doesn't make the content last longer."""
        return (min(row["ended"], self.approval_until(row)) if sound else row["ended"]) + CONTENT_DAYS * DAY

    def list(self, who):
        self.now()
        runs = [row["run"] for row in self.query(
            "SELECT run FROM run WHERE tenant = ? AND project = ? ORDER BY run", who[:2])]
        for run in runs:
            with contextlib.suppress(Refused):  # The list stays readable, also if this can't be written.
                self.find_change(who, run)
        return [run for run in runs if self.is_visible(self.row(who, run))]

    def is_visible(self, row):
        if row is None:
            return False
        who = Caller(row["tenant"], row["project"], None)
        # The dates of a changed run mean nothing, so they can't hide it.
        return row["ended"] is None or self.now() < row["ended"] + AUDIT_DAYS * DAY or (
            not self.sound(who, row["run"], row) and not self.marked(who, row["run"], row))

    def visible(self, who, run, decision=True):
        self.now()  # Without a clock that can be believed nothing is read.
        row = self.row(who, run)
        if not self.is_visible(row):
            raise Refused("PERMISSION_DENIED")  # The same answer whether it exists or not.
        if decision and not self.sound(who, run, row):
            with contextlib.suppress(Refused):
                self.find_change(who, run)
            raise Refused("RECOVERY_BLOCKED")
        return row

    def status(self, who, run):
        with self.guard:
            row, files = self.visible(who, run), self.file_rows(who, run)
            return row | {"files": [file[0] for file in files], "binding": binding(row, files)}

    def audit(self, who, run):
        with self.guard:
            row = self.visible(who, run, decision=False)
            sound = self.sound(who, run, row)
            with contextlib.suppress(Refused):  # The audit stays readable, also if this can't be written.
                self.find_change(who, run)
            return [parse(event["body"]) for event in self.rows("event", who, run, "number")], sound

    def read(self, who, run, kind):
        with self.guard:
            row = self.visible(who, run)
            if row["content"] != "kept" or row["ended"] is not None and self.now() >= self.content_until(row):
                raise Refused("expired")
            return self.load(who, run, kind, self.file_rows(who, run))

    # Deletion and start

    def delete(self, who):
        """A user deletes the content of the project. The answer names what stays."""
        receipt, problem = {}, None
        self.deleting.append(who[:2])  # Before all that can wait or fail. Until it is removed, nothing is admitted.
        try:
            if self.closing:
                raise Refused("closed")
            runs = [row["run"] for row in self.query(
                "SELECT run FROM run WHERE tenant = ? AND project = ? ORDER BY run", who[:2])]
            for run in runs:  # Without the lock, because stopping takes time and others want to work.
                ended = False
                with contextlib.suppress(Refused):
                    row = self.row(who, run)
                    ended = row is None or self.has_ended(who, run, row)
                if not ended:
                    with contextlib.suppress(Refused):  # Below it is tried again.
                        self.stop(who, run, "CANCELLED")
            self.doomed.pop(who[:2], None)  # An earlier deletion may have failed.
            try:
                self.count()  # A run that is missing may come back.
            except Refused as refusal:
                problem = refusal
                self.doomed[who[:2]] = "CANCELLED", None
        except BaseException:
            self.doomed[who[:2]] = "CANCELLED", None
            raise
        finally:
            self.deleting.remove(who[:2])
        self.now()
        for run in runs:
            try:
                with self.guard:  # Otherwise the run can be accepted between the check and the stop.
                    self.find_change(who, run)
                    if not self.is_visible(self.row(who, run)):
                        continue
                    if self.row(who, run)["ended"] is None:
                        self.stop(who, run, "CANCELLED")
                    self.expire(who, run)
                    row = self.row(who, run)
            except Refused as refusal:  # The other runs are still stopped and deleted.
                problem = problem or refusal
                continue
            receipt[run] = {"content": row["content"], "stays": "audit metadata",
                            "readers": "members of the project", "until": row["ended"] + AUDIT_DAYS * DAY}
        if problem:
            raise problem
        return receipt

    def expire(self, who, run):
        with self.guard:
            if self.row(who, run)["content"] == "kept":
                there = ()
                try:
                    with opened(folder(who, run), inside=self.files) as inside:
                        there = names(inside)
                except FileNotFoundError:
                    pass
                except OSError:
                    there = None
                missing = "unknown" if there is None else [
                    kind for kind, name, _ in self.file_rows(who, run) if name not in there]
                self.step(who, run, "expired", TERMINAL, lambda row: row.update(content="expired"),
                          note={"missing": missing} if missing else None)
            cleared = False
            with contextlib.suppress(OSError):  # The next pass tries again.
                cleared = self.clear(folder(who, run))
            if self.row(who, run)["content"] == "expired" and cleared:
                self.step(who, run, "deleted", TERMINAL, lambda row: row.update(content="deleted"))

    def find_change(self, who, run):
        """End a changed run, or end it again. Its dates mean nothing, so its periods begin now."""
        with self.guard:
            row = self.row(who, run)
            if row is None or self.sound(who, run, row) or row["ended"] is not None and self.marked(who, run, row):
                return
            if row["ended"] is None:
                self.stop(who, run, "RECOVERY_BLOCKED")
            else:
                self.doomed[who.tenant, who.project, run] = "RECOVERY_BLOCKED", None
                for name in self.both(who, run):
                    self.halt(name)
                self.end(who, run, "RECOVERY_BLOCKED", clean=self.gone(who, run))

    def everything(self):
        rows = self.query("SELECT * FROM run")
        return [(Caller(row["tenant"], row["project"], "core"), row["run"], row) for row in rows]

    def tidy(self):
        """Once a day and at every start."""
        with self.guard:
            self.now()
            try:
                self.count()
                runs = self.everything()
            except Refused:
                self.halt_all()
                raise
            self.unexpected.clear()
            problem = None
            try:
                with self.transaction():
                    self.write("UPDATE store SET seen = max(seen, ?)", (self.seen,))
            except Refused as refusal:
                problem = refusal
            for who, run, _ in runs:
                try:
                    self.keep_periods(who, run)
                except Refused as refusal:  # The other runs still get their turn.
                    problem = problem or refusal
                    self.halt_active(self.both(who, run))  # Nobody can say whether it may go on.
            try:
                runs = self.everything()
            except Refused:
                self.halt_all()
                raise
            with contextlib.suppress(Refused):  # Also those that couldn't be stopped when their run ended.
                self.left_over({row["container"] for _, _, row in runs if row["ended"] is None})
            owners = {folder(who, run): (who, run) for who, run, _ in runs}
            for directory in names(self.files):
                try:
                    self.sweep(directory, owners)
                except OSError:
                    self.unexpected.add(directory)
                except Refused as refusal:  # The other directories still get their turn.
                    problem = problem or refusal
            if problem:
                raise problem
            self.halted.clear()  # All of their runs have ended.

    def keep_periods(self, who, run):
        self.find_change(who, run)
        row = self.row(who, run)
        if row["ended"] is None:
            if order := self.doomed.get((who.tenant, who.project, run)):  # Try again what couldn't be written.
                self.stop(who, run, *order)
            elif self.actual < self.approval_until(row):
                if row["container"] not in self.halted:
                    return
                self.stop(who, run, "ACCOUNTING_UNKNOWN")
            else:
                self.stop(who, run, "APPROVAL_EXPIRED")
            row = self.row(who, run)
        until = self.content_until(row, self.sound(who, run, row))
        if row["content"] == "expired" or row["content"] == "kept" and self.actual >= until:
            self.expire(who, run)
        # As long as content or a container is left, the audit has to say whose it is.
        if self.row(who, run)["content"] == "deleted" and self.actual >= row["ended"] + AUDIT_DAYS * DAY:
            if self.gone(who, run):
                with self.transaction():
                    self.write(f"DELETE FROM run WHERE {KEY}", (who.tenant, who.project, run))
                    self.write("UPDATE store SET runs = runs - 1", ())

    def recover(self, left):
        """End what was interrupted. "left" names the containers that still run."""
        crashed = self.query("SELECT open FROM store")[0]["open"]  # Or an order to stop couldn't be written.
        for who, run, row in self.everything():
            if row["ended"] is not None:
                continue
            clean = not self.both(who, run) & left
            waiting = row["state"] == "verifying" and row["results"] and "fail" not in row["results"]
            if crashed or not waiting or not clean or not self.sound(who, run, row):
                reason = "ACCOUNTING_UNKNOWN" if row["container"] else "INTERRUPTED"
                self.end(who, run, reason if clean else "CLEANUP_UNCONFIRMED", clean=clean)
        self.tidy()
        try:
            self.mark_open(lambda: True)  # Last: until now nobody could give an order.
        except Refused:  # After an unclear error the row decides, as for every step.
            if not self.query("SELECT open FROM store")[0]["open"]:
                raise
        self.ready = True
