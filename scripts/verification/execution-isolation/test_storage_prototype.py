#!/usr/bin/env python3
"""STORE-01 to STORE-19 of .kiro/specs/execution-isolation/qualification/restore-cases.md."""

import contextlib
import ctypes
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import sqlite3
import tempfile
import threading
import traceback
import unittest
from unittest import mock

import storage_prototype as storage
from storage_prototype import DAY, Caller, Refused, Store

START = 1_800_000_000
ANN = Caller("acme", "shop", "ann")
SAME_TENANT = Caller("acme", "bank", "bob")
OTHER_TENANT = Caller("evil", "shop", "eve")
MARKER = b"MARKER-7f3a"
DOCUMENTS = {"evidence": b"evidence", "verification": b"verification"}
ANY_CHANGE = {"limits": (10**12, 10**12)}  # These cases change the clock freely; STORE-23 tests its limits.


class Containers:
    """Stands in for Docker: one file per running container, so that it survives a crash of the core."""

    def __init__(self, place):
        self.place = place
        place.mkdir(exist_ok=True)

    def create(self, name):
        os.close(os.open(self.place / name, os.O_CREAT | os.O_EXCL))

    def stop(self, name):
        (self.place / name).unlink(missing_ok=True)
        return True

    def running(self):
        return sorted(os.listdir(self.place))


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


@contextlib.contextmanager
def full_disk(limit=0):
    """The kernel refuses every write beyond this position of a file."""
    before = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, before[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, before)


def steps(store, run="r1", caller=ANN):
    """The whole life of a run, one function per step."""
    return {
        "admitted": lambda: store.admit(caller, run, b"input " + run.encode(), obligations=2, reserved=100),
        "worker": lambda: store.dispatch(caller, run),
        "worked": lambda: (stop_all(store), store.worked(caller, run, b"candidate", spent=30)),
        "verifier": lambda: store.dispatch(caller, run),
        "verified": lambda: (stop_all(store), store.verified(
            caller, run, b"seen", ["pass", "pass"], spent=20, **DOCUMENTS)),
        "accepted": lambda: store.accept(caller, run, store.status(caller, run)["binding"]),
    }


def stop_all(store):
    """What the core does before "worked" and "verified": the container is gone."""
    for name in store.containers.running():
        store.containers.stop(name)


class Cases(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.place, self.clock = self.root / "store", Clock()
        self.containers = Containers(self.root / "containers")
        storage.create(self.place, START)
        self.stores = []
        self.addCleanup(lambda: [store.close() for store in self.stores])

    def open(self, **options):
        for store in self.stores:
            store.close()
        self.stores = [Store(self.place, self.containers, clock=self.clock, **ANY_CHANGE, **options)]
        return self.stores[0]

    def refused(self, code, call, *arguments, **options):
        with self.assertRaises(Refused) as caught:
            call(*arguments, **options)
        self.assertEqual(caught.exception.code, code)

    def until(self, last, store, run="r1", caller=ANN):
        for name, step in steps(store, run, caller).items():
            step()
            if name == last:
                return

    def files(self):
        return sorted(path for path in (self.place / "files").rglob("*") if path.is_file())

    def put_back(self, clean):
        """An older content in the same directory, because the core refuses a copy of its directory."""
        for path in self.place.iterdir():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        shutil.copytree(clean, self.place, dirs_exist_ok=True)

    def edit(self, statement, *values):
        """Change the database behind the core's back."""
        with contextlib.closing(sqlite3.connect(self.place / "db")) as db, db:
            self.assertGreater(db.execute(statement, values).rowcount, 0)

    def test_store_01_all_steps(self):
        store = self.open()
        self.until("accepted", store)
        events, sound = store.audit(ANN, "r1")
        names = ["admitted", "dispatched", "worked", "dispatched", "verified", "accepted"]
        self.assertEqual(([event["step"] for event in events], sound), (names, True))
        status = self.open().status(ANN, "r1")
        self.assertEqual([status[name] for name in ("state", "used", "approver")], ["accepted", 50, "ann"])
        self.assertEqual(self.stores[0].read(ANN, "r1", "candidate"), b"candidate")
        db = self.stores[0].db
        values = {name: db.execute(f"PRAGMA {name}").fetchone()[0] for name in storage.SETTINGS}
        self.assertEqual(values, {"journal_mode": "delete", "synchronous": 3, "foreign_keys": 1, "secure_delete": 1})
        tables = db.execute("SELECT strict FROM pragma_table_list WHERE name IN ('run', 'file', 'event')").fetchall()
        self.assertEqual([row[0] for row in tables], [1, 1, 1])
        self.assertEqual(self.place.stat().st_mode & 0o777, 0o700)

    def test_order_on_disk(self):
        """A kill can't show a missing fsync, so this at least checks that each one is there, and when."""
        store, order, fsync, commit = self.open(), [], os.fsync, storage.Store.commit
        folder = storage.folder(ANN, "r1")

        def synced(handle):
            path = Path(os.readlink(f"/proc/self/fd/{handle}"))
            order.append(path.name if path.is_dir() else "content")
            fsync(handle)

        def committed(store):
            commit(store)
            order.append("COMMIT")

        with mock.patch.object(os, "fsync", synced), mock.patch.object(storage.Store, "commit", committed):
            steps(store)["admitted"]()
            self.assertEqual(order[:4], ["content", folder, "files", "COMMIT"])
            store.stop(ANN, "r1", "CANCELLED")
            order.clear()
            store.delete(ANN)
            self.assertEqual(order, ["COMMIT", folder, "files", "COMMIT"])

    def test_reading_during_a_step_of_another_thread(self):
        store, seen, write = self.open(), [], Store.write
        self.until("admitted", store)
        reader = threading.Thread(target=lambda: seen.append(store.list(ANN)))

        def slow(statement, values):
            write(store, statement, values)
            if not reader.ident:
                reader.start()
                reader.join(0.2)

        with mock.patch.object(store, "write", slow), mock.patch.object(store, "commit", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, steps(store, "never committed")["admitted"])
        reader.join()
        self.assertEqual(seen, [["r1"]])

    def test_steps_in_the_wrong_order(self):
        store, names = self.open(), list(steps(None))
        for done in range(1, len(names)):
            run = f"until {names[done - 1]}"
            self.until(names[done - 1], store, run)
            before, running = store.audit(ANN, run), self.containers.running()
            for name in names:
                # "worker" and "verifier" are the same call, and which one comes next depends on the state.
                if name == names[done] or {name, names[done]} == {"worker", "verifier"}:
                    continue
                with self.subTest(run, then=name), mock.patch(f"{__name__}.stop_all"):
                    self.refused("state", steps(store, run)[name])
                    self.assertEqual((store.audit(ANN, run), self.containers.running()), (before, running))
            stop_all(store)

    def test_failed_obligation_whose_rejection_was_lost(self):
        store = self.open()
        self.until("verifier", store)
        stop_all(store)
        with mock.patch.object(store, "stop"):
            store.verified(ANN, "r1", b"seen", ["pass", "fail"], spent=1, **DOCUMENTS)
        self.refused("state", store.accept, ANN, "r1", store.status(ANN, "r1")["binding"])
        self.assertEqual(self.open().status(ANN, "r1")["state"], "blocked")

    def test_not_accepted(self):
        for change, code in (
            (dict(results=["pass", "fail"]), "state"),
            (dict(results=["pass"]), "EVIDENCE_IDENTITY_MISMATCH"),
            (dict(results=["pass"] * 3), "EVIDENCE_IDENTITY_MISMATCH"),
            (dict(results=[]), "EVIDENCE_IDENTITY_MISMATCH"),
            (dict(results=["pass", "unknown word"]), "EVIDENCE_IDENTITY_MISMATCH"),
            (dict(spent=71), "BUDGET_EXHAUSTED"),
            (dict(binding="0" * 64), "EVIDENCE_IDENTITY_MISMATCH"),
            (dict(policy="newer"), "EVIDENCE_IDENTITY_MISMATCH"),
        ):
            with self.subTest(change):
                run = json.dumps(change)
                store = self.open()
                self.until("verifier", store, run)
                stop_all(store)

                def finish():
                    results = change.get("results", ["pass", "pass"])
                    store.verified(ANN, run, b"seen", results, spent=change.get("spent", 20), **DOCUMENTS)
                    store.policy = change.get("policy", store.policy)
                    store.accept(ANN, run, change.get("binding", store.status(ANN, run)["binding"]))

                self.refused(code, finish)
                self.assertNotEqual(store.status(ANN, run)["state"], "accepted")
        self.assertEqual(store.status(ANN, '{"results": ["pass", "fail"]}')["state"], "rejected")

    def test_store_02_03_12_killed_at_every_system_call(self):
        # The program starts with a run that was interrupted while its container was running.
        self.until("worker", self.open(), "old")
        self.stores.pop().close()
        libc = ctypes.CDLL(None, use_errno=True)
        libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        trace_me, run_to_system_call = 0, 24

        def life(root, report):
            clock = Clock()
            store = Store(root / "store", Containers(root / "containers"), clock=clock, **ANY_CHANGE)
            for name, step in steps(store).items():
                step()
                os.write(report, f"r1 {name}\n".encode())
            self.until("worker", store, "r2")
            store.stop(ANN, "r2", "CANCELLED", spent=5)
            os.write(report, b"r2 ended\n")
            for days, word in ((30, b"files gone\n"), (180, b"rows gone\n")):
                clock.now = START + days * DAY
                os.write(report, f"clock {clock.now}\n".encode())
                store.tidy()
                os.write(report, word)
            store.close()

        def clock_at(reported):
            return Clock(max([START] + [int(line.split()[1]) for line in reported if line.startswith("clock ")]))

        def copy(place, containers):
            root = Path(tempfile.mkdtemp(dir=self.root))
            shutil.copytree(place, root / "store")
            name = (root / "store" / "id").read_text().split()[0]
            (root / "store" / "id").unlink()
            storage.identify(root / "store", name)  # The core refuses a copy.
            shutil.copytree(containers, root / "containers")
            return root

        def killed_at(number, program, root):
            """Run it up to that system call. Returns what it reported, and whether it ended before."""
            read, write = os.pipe()
            child = os.fork()
            if not child:
                try:
                    libc.ptrace(trace_me, 0, None, None)
                    os.kill(os.getpid(), signal.SIGSTOP)
                    program(root, write)
                    os._exit(0)
                finally:
                    os._exit(1)
            os.close(write)
            os.waitpid(child, 0)
            for _ in range(2 * number + 1):  # Each call stops twice, before and after it.
                libc.ptrace(run_to_system_call, child, None, None)
                _, status = os.waitpid(child, 0)
                if os.WIFEXITED(status):
                    self.assertEqual(os.WEXITSTATUS(status), 0)
                    break
            else:
                os.kill(child, signal.SIGKILL)
                os.waitpid(child, 0)
            with open(read, "rb") as stream:
                return stream.read().decode().splitlines(), os.WIFEXITED(status)

        def check(root, reported):
            journal = root / "store" / "db-journal"
            hot = journal.exists() and journal.read_bytes()[:8] == bytes.fromhex("d9d505f920a163d7")
            containers = Containers(root / "containers")
            store = Store(root / "store", containers, clock=clock_at(reported), **ANY_CHANGE)
            self.assertEqual(containers.running(), [])
            kept = 0
            for run in store.list(ANN):
                status = store.status(ANN, run)
                events, sound = store.audit(ANN, run)
                names = [event["step"] for event in events]
                self.assertTrue(sound)
                self.assertIn(status["state"], ("accepted", "verifying", "blocked", "cancelled"))
                self.assertEqual(status["state"] == "accepted", "accepted" in names)
                self.assertEqual(status["state"] == "accepted", status["approver"] is not None)
                if status["state"] == "blocked":
                    may_have_run = events[names.index("ended") - 1]["run"]["container"] is not None
                    self.assertEqual(status["reason"], "ACCOUNTING_UNKNOWN" if may_have_run else "INTERRUPTED")
                    self.assertEqual(status["used"] == status["reserved"], may_have_run)
                if status["content"] == "kept":
                    for kind in status["files"]:
                        store.read(ANN, run, kind)
                        kept += 1
                else:
                    self.assertEqual(status["content"], "deleted")
                if run == "r1" and "r1 accepted" in reported:
                    self.assertEqual(status["state"], "accepted")
            if "r1 admitted" in reported and "files gone" not in reported:
                self.assertIn("r1", store.list(ANN))
            if "files gone" in reported:
                self.assertEqual(kept, 0)
            self.assertEqual(len([path for path in (root / "store" / "files").rglob("*") if path.is_file()]), kept)
            store.close()
            shutil.rmtree(root)
            return hot

        # Four processes at once, each for every fourth system call.
        workers = []
        for offset in range(4):
            worker = os.fork()
            if not worker:
                code = 1
                try:
                    number, hot, ended, again = offset, 0, False, 0
                    while not ended:
                        root = copy(self.place, self.containers.place)
                        reported, ended = killed_at(number, life, root)
                        # STORE-41: the start after the crash is killed too, each time at another place.
                        second = copy(root / "store", root / "containers")

                        def recovery(root, report):
                            place, containers = root / "store", Containers(root / "containers")
                            Store(place, containers, clock=clock_at(reported), **ANY_CHANGE).close()

                        again += not killed_at(number * 7 % 400, recovery, second)[1]
                        check(second, reported)
                        hot += check(root, reported)
                        number += 4
                    self.assertGreater(number, 1000)
                    self.assertGreater(hot, 0, "no kill in the middle of a commit")
                    self.assertGreater(again, 100, "the recovery was hardly ever killed")
                    print(f"system calls {number - 4}, in a commit {hot}, recovery killed {again}", flush=True)
                    code = 0
                except BaseException:
                    print("system call", number, reported)
                    traceback.print_exc()
                finally:
                    os._exit(code)
            workers.append(worker)
        self.assertEqual([os.waitpid(worker, 0)[1] for worker in workers], [0] * 4)

    def test_store_03_interrupted(self):
        for last, state, reason, used in (
            ("admitted", "blocked", "INTERRUPTED", 0),
            ("worker", "blocked", "ACCOUNTING_UNKNOWN", 100),
            ("worked", "blocked", "INTERRUPTED", 30),
            ("verifier", "blocked", "ACCOUNTING_UNKNOWN", 100),
            ("verified", "verifying", None, 50),
        ):
            with self.subTest(last):
                self.until(last, self.open(), last)
                status = self.open().status(ANN, last)
                self.assertEqual([status[name] for name in ("state", "reason", "used")], [state, reason, used])
                self.assertEqual(self.containers.running(), [])
        store = self.open()
        self.until("worker", store, "stopping")
        with mock.patch.object(self.containers, "stop", side_effect=[False, False, KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                store.stop(ANN, "stopping", "CANCELLED")
        status = self.open().status(ANN, "stopping")
        self.assertEqual([status["state"], status["used"], self.containers.running()], ["blocked", 100, []])

    def test_store_03_cleanup_not_confirmed(self):
        def stop(name):
            return name not in self.containers.running()

        for last in ("worker", "verifier"):
            for finish in (lambda: self.stores[0].stop(ANN, run, "CANCELLED"), self.open):
                run = f"{last} {finish.__name__}"
                with self.subTest(run):
                    self.until(last, self.open(), run)
                    with mock.patch.object(self.containers, "stop", stop):
                        finish()
                    status = self.stores[0].status(ANN, run)
                    self.assertEqual((status["state"], status["reason"]), ("blocked", "CLEANUP_UNCONFIRMED"))
                    self.assertEqual(self.containers.running(), [status["container"]])
                    self.open()  # The next start tries again.
                    self.assertEqual(self.containers.running(), [])

    def test_store_03_stopped_while_the_verifier_runs(self):
        store = self.open()
        self.until("verifier", store)
        store.stop(ANN, "r1", "CANCELLED")
        self.assertEqual((store.status(ANN, "r1")["state"], self.containers.running()), ("cancelled", []))

    def test_store_04_first_commit_wins(self):
        store = self.open()
        for reason, state in (("CANCELLED", "cancelled"), ("REVOKED", "blocked"), ("BUDGET_EXHAUSTED", "blocked")):
            before, after = f"before {reason}", f"after {reason}"
            self.until("verified", store, before)
            binding = store.status(ANN, before)["binding"]
            store.stop(ANN, before, reason)
            self.refused("state", store.accept, ANN, before, binding)
            self.assertEqual(store.status(ANN, before)["state"], state)
            self.until("accepted", store, after)
            self.refused("state", store.stop, ANN, after, reason)
            self.assertEqual(store.status(ANN, after)["state"], "accepted")

        def attempt(call, *arguments):
            barrier.wait()
            with contextlib.suppress(Refused):
                call(*arguments)
                won.append(call.__name__)

        for number in range(20):
            run, won, barrier = f"race {number}", [], threading.Barrier(2)
            self.until("verified", store, run)
            calls = ((store.accept, ANN, run, store.status(ANN, run)["binding"]), (store.stop, ANN, run, "CANCELLED"))
            threads = [threading.Thread(target=attempt, args=call) for call in calls]
            [thread.start() for thread in threads]
            [thread.join() for thread in threads]
            self.assertEqual(won, [{"accepted": "accept", "cancelled": "stop"}[store.status(ANN, run)["state"]]])

    def test_store_04_cancelled_while_the_container_is_created(self):
        store = self.open()
        self.until("admitted", store)
        create, threads = self.containers.create, []

        def slow(name):
            threads.append(threading.Thread(target=store.stop, args=(ANN, "r1", "CANCELLED")))
            threads[0].start()
            threads[0].join(0.2)
            create(name)

        with mock.patch.object(self.containers, "create", slow):
            store.dispatch(ANN, "r1")
        threads[0].join()
        self.assertEqual((store.status(ANN, "r1")["state"], self.containers.running()), ("cancelled", []))

    def test_store_05_changed_audit_or_rows(self):
        changes = {
            "event removed": "DELETE FROM event WHERE number = 2",
            "event changed": "UPDATE event SET body = replace(body, 'ann', 'bob') WHERE number = 1",
            "event unreadable": "UPDATE event SET body = 'x' WHERE number = 5",
            "event of another type": "UPDATE event SET body = '[]' WHERE number = 5",
            "last event removed": "DELETE FROM event WHERE number = 5",
            "all events removed": "DELETE FROM event",
            "number": "UPDATE run SET events = 4",
            "last hash": "UPDATE run SET head = '0'",
            "state": "UPDATE run SET state = 'accepted'",
            "budget": "UPDATE run SET reserved = 1000",
            "use": "UPDATE run SET used = 0",
            "approval": "UPDATE run SET approver = 'eve'",
            "results": "UPDATE run SET results = 'x'",
            "digest": "UPDATE file SET digest = '0' WHERE kind = 'candidate'",
            "file removed": "DELETE FROM file WHERE kind = 'observations'",
        }
        clean = self.root / "clean"
        self.until("verified", self.open())
        binding = self.stores[0].status(ANN, "r1")["binding"]
        self.stores.pop().close()
        shutil.copytree(self.place, clean)
        for name, statement in changes.items():
            with self.subTest(name):
                self.put_back(clean)
                store = self.open()
                self.edit(statement)
                self.refused("RECOVERY_BLOCKED", store.status, ANN, "r1")
                self.assertFalse(store.audit(ANN, "r1")[1])
                self.refused("RECOVERY_BLOCKED", store.accept, ANN, "r1", binding)
                # The next start finds it too, and says so.
                self.open()
                last = self.stores[0].audit(ANN, "r1")[0][-1]["run"]
                self.assertEqual((last["state"], last["reason"]), ("blocked", "RECOVERY_BLOCKED"))
                self.assertEqual(last["used"], last["reserved"])
                self.refused("RECOVERY_BLOCKED", self.stores[0].accept, ANN, "r1", binding)
                self.refused("RECOVERY_BLOCKED", self.stores[0].status, ANN, "r1")

    def test_store_05_any_column_changed_while_a_container_runs(self):
        self.until("worker", self.open())
        self.stores.pop().close()
        clean, container = self.root / "clean", self.containers.running()[0]
        shutil.copytree(self.place, clean)
        with contextlib.closing(sqlite3.connect(self.place / "db")) as db:
            columns = [row[1] for row in db.execute("PRAGMA table_info(run)")]
        for column in columns:
            for value in ("accepted", "x", 0, 10**12, None):
                for finish in ("stop", "start"):
                    with self.subTest(column=column, value=value, finish=finish):
                        self.clock.now = START
                        for store in self.stores:
                            store.close()
                        self.stores.clear()
                        self.put_back(clean)
                        (self.containers.place / container).touch()
                        # The start would stop the container before anything has been changed.
                        with mock.patch.object(self.containers, "running", return_value=[]):
                            with mock.patch.object(Store, "recover"):
                                store = self.open()
                        if store.row(ANN, "r1")[column] == value:
                            continue
                        try:
                            self.edit(f"UPDATE run SET {column} = ?", value)
                        except sqlite3.IntegrityError:
                            continue  # The database itself refuses this value.
                        if finish == "stop":
                            with contextlib.suppress(Refused):
                                store.stop(ANN, "r1", "CANCELLED")
                        else:
                            with contextlib.suppress(Refused):
                                self.open()
                        self.assertEqual(self.containers.running(), [])
                        self.assertRaises(Refused, store.accept, ANN, "r1", "")
                        if column in columns[:3]:
                            self.refused("RECOVERY_BLOCKED", self.open)
                            continue
                        store = self.open()
                        self.assertFalse(store.is_visible(store.row(ANN, "r1")) and store.audit(ANN, "r1")[1])
                        if column != "ended":  # Nothing else says when the run ended.
                            self.clock.now += 365 * DAY
                            self.assertEqual((self.open().list(ANN), self.files()), ([], []))

    def test_store_05_no_later_step_repairs_a_changed_run(self):
        for statement in ("UPDATE run SET approver = 'eve'", "UPDATE run SET used = 0"):
            begin, run = self.clock.now, statement
            self.until("accepted", self.open(), run)
            self.edit(statement + " WHERE run = ?", run)
            for days in (0, 30, 31, 179):
                self.clock.now = begin + days * DAY
                store = self.open()
                store.tidy()
                self.refused("RECOVERY_BLOCKED", store.status, ANN, run)
                self.assertFalse(store.audit(ANN, run)[1])
            self.assertEqual(self.files(), [])

    def test_store_06_older_database_is_not_found(self):
        self.until("verified", self.open())
        self.stores.pop().close()
        old = (self.place / "db").read_bytes()
        store = self.open()
        store.accept(ANN, "r1", store.status(ANN, "r1")["binding"])
        self.stores.pop().close()
        (self.place / "db").write_bytes(old)
        self.assertEqual(self.open().status(ANN, "r1")["state"], "verifying")

    def test_store_07_disk_full(self):
        for number, name in enumerate(steps(None)):
            for limit in (0, 512, 1024, 4096, 8192, 16384):
                with self.subTest(name, limit=limit):
                    store, run = self.open(), f"{name} {limit}"
                    if number:
                        self.until(list(steps(None))[number - 1], store, run)
                    before = store.audit(ANN, run) if number else None
                    running = self.containers.running() if name in ("worker", "verifier") else []
                    failed = False
                    with full_disk(limit):
                        try:
                            steps(store, run)[name]()
                        except Refused as refusal:
                            failed = refusal.code
                    if failed:
                        self.assertEqual((failed, self.containers.running()), ("AUDIT_UNAVAILABLE", running))
                        if number:
                            self.assertEqual(store.audit(ANN, run), before)
                        else:
                            self.assertNotIn(run, store.list(ANN))
                        steps(store, run)[name]()  # The disk has space again.
                    else:
                        self.assertNotEqual(limit, 0)
                    self.assertTrue(store.audit(ANN, run)[1])

    def test_store_07_sqlite_rolls_back_by_itself(self):
        store, seen = self.open(), []
        self.until("admitted", store)
        store.db.execute(f"PRAGMA max_page_count = {store.db.execute('PRAGMA page_count').fetchone()[0]}")
        execute = store.write

        def write(statement, values):
            try:
                execute(statement, values)
            except sqlite3.OperationalError as error:
                seen.append((error.sqlite_errorname, store.db.in_transaction))
                raise

        with mock.patch.object(store, "write", write):
            for number in range(200):
                runs = store.list(ANN)
                try:
                    store.admit(ANN, f"more {number}", b"x", obligations=1, reserved=1)
                except Refused as refusal:
                    self.assertEqual(refusal.code, "AUDIT_UNAVAILABLE")
                    break
        self.assertEqual(seen, [("SQLITE_FULL", False)])
        self.assertEqual(store.list(ANN), runs)
        self.assertRaises(sqlite3.OperationalError, store.write, "DELETE FROM run", ())
        self.assertEqual(store.list(ANN), runs)

    def test_store_07_stopping_still_works(self):
        store = self.open()
        for last in ("worker", "verified"):
            self.until(last, store, last)
            with full_disk():
                self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, last, "CANCELLED")
            self.assertEqual(self.containers.running(), [])
            # The order to stop isn't on disk, but it counts.
            if last == "verified":
                self.refused("AUDIT_UNAVAILABLE", store.accept, ANN, last, store.status(ANN, last)["binding"])
            used = store.status(ANN, last)["used"]
            store.stop(ANN, last, "CANCELLED", spent=7)
            status = store.status(ANN, last)
            self.assertEqual((status["state"], status["used"]), ("cancelled", used + 7))

    def test_store_07_no_admission_without_space(self):
        store = self.open(minimum_free=2**60)
        self.refused("AUDIT_UNAVAILABLE", steps(store)["admitted"])
        self.assertEqual((store.list(ANN), self.files()), ([], []))

    def test_commit_that_reports_an_error_but_happened(self):
        store = self.open()
        self.until("verified", store)
        binding, commit = store.status(ANN, "r1")["binding"], store.commit

        def unclear():
            commit()
            raise sqlite3.OperationalError("disk I/O error")

        with mock.patch.object(store, "commit", unclear):
            store.accept(ANN, "r1", binding)
        events, sound = store.audit(ANN, "r1")
        self.assertEqual(([event["step"] for event in events].count("accepted"), sound), (1, True))

    def test_store_08_text_of_a_worker(self):
        store = self.open()
        self.until("worker", store)
        stop_all(store)
        store.worked(ANN, "r1", b'{"files": {"' + MARKER + b'": ""}}', spent=1)
        store.dispatch(ANN, "r1")
        self.refused("reason", store.stop, ANN, "r1", MARKER.decode())
        self.refused("EVIDENCE_IDENTITY_MISMATCH", store.verified, ANN, "r1", b"seen", [MARKER.decode(), "pass"], 1, **DOCUMENTS)
        found = [path for path in self.root.rglob("*") if path.is_file() and MARKER in path.read_bytes()]
        folder = self.place / "files" / storage.folder(ANN, "r1")
        self.assertEqual([path.parent for path in found], [folder])

    def test_store_09_other_projects(self):
        store = self.open()
        self.until("verified", store)
        binding = store.status(ANN, "r1")["binding"]
        for stranger in (SAME_TENANT, OTHER_TENANT):
            for run in ("r1", "does not exist"):
                for call in (
                    lambda: store.read(stranger, run, "candidate"),
                    lambda: store.status(stranger, run),
                    lambda: store.audit(stranger, run),
                    lambda: store.accept(stranger, run, binding),
                    lambda: store.stop(stranger, run, "CANCELLED"),
                ):
                    self.refused("PERMISSION_DENIED", call)
            self.assertEqual((store.list(stranger), store.delete(stranger)), ([], {}))
        self.assertEqual((store.list(ANN), store.read(ANN, "r1", "candidate")), (["r1"], b"candidate"))
        # Different projects whose names look alike when joined.
        self.assertNotEqual(storage.folder(Caller("a", "bc", ""), "d"), storage.folder(Caller("ab", "c", ""), "d"))

    def test_store_10_equal_content(self):
        store = self.open()
        self.until("accepted", store)
        self.clock.now += DAY
        self.until("accepted", store, caller=SAME_TENANT)
        self.assertEqual(len(self.files()), 10)
        self.clock.now = START + 30 * DAY
        store.tidy()
        self.refused("expired", store.read, ANN, "r1", "candidate")
        self.assertEqual((store.read(SAME_TENANT, "r1", "candidate"), len(self.files())), (b"candidate", 5))

    def test_store_11_deadlines(self):
        store = self.open()
        self.until("accepted", store, "a run with a long name")
        run = "a run with a long name"
        self.clock.now = START + 30 * DAY - 1
        store.tidy()
        self.assertEqual(store.read(ANN, run, "input"), b"input " + run.encode())
        self.clock.now += 1
        self.refused("expired", store.read, ANN, run, "input")  # Before anything has been deleted.
        self.assertEqual(len(self.files()), 5)
        store = self.open()
        self.assertEqual((self.files(), os.listdir(self.place / "files")), ([], []))
        self.assertEqual(store.status(ANN, run)["state"], "accepted")
        self.assertEqual(len(store.audit(ANN, run)[0][-1]["files"]), 5)
        self.clock.now = START + 180 * DAY - 1
        store.tidy()
        self.assertEqual(store.list(ANN), [run])
        self.clock.now += 1
        self.refused("PERMISSION_DENIED", store.audit, ANN, run)
        self.assertEqual(store.list(ANN), [])
        self.assertIn(run.encode(), (self.place / "db").read_bytes())
        self.open()
        self.assertNotIn(run.encode(), (self.place / "db").read_bytes())

    def test_store_11_off_for_a_year(self):
        self.until("accepted", self.open())
        self.clock.now += 365 * DAY
        self.assertEqual((self.open().list(ANN), self.files()), ([], []))

    def test_store_13_files_without_a_row(self):
        store = self.open()
        self.until("verified", store)
        folder = self.place / "files" / storage.folder(ANN, "r1")
        for again in (store.tidy, self.open):
            (folder / ("a" * 32)).write_bytes(b"x")
            (self.place / "files" / ("b" * 64)).mkdir()
            (self.place / "files" / ("b" * 64) / ("a" * 32)).write_bytes(b"x")
            again()
            self.assertEqual((len(self.files()), len(os.listdir(self.place / "files"))), (5, 1))
        # The daily pass while a step is writing: its file stays.
        store, step = self.stores[0], Store.step

        def tidy_first(*arguments, **options):
            store.tidy()
            return step(store, *arguments, **options)

        with mock.patch.object(store, "step", tidy_first):
            steps(store, "r2")["admitted"]()
        self.assertEqual(store.read(ANN, "r2", "input"), b"input r2")

    def test_store_13_file_that_appears_during_the_daily_pass(self):
        store, late, names = self.open(), [], storage.names
        self.until("worker", store)

        def listing(handle):
            found = names(handle)
            if Path(os.readlink(f"/proc/self/fd/{handle}")).name == storage.folder(ANN, "r1") and not late:
                late.append(store.file(ANN, "r1", "candidate", b"late"))
                late[0].__enter__()
            return found

        with mock.patch.object(storage, "names", listing):
            store.tidy()
        self.assertIn(b"late", [path.read_bytes() for path in self.files()])
        late[0].__exit__(None, None, None)
        self.assertEqual(len(self.files()), 1)

    def test_store_13_daily_pass_all_the_time(self):
        store, done, problems = self.open(), threading.Event(), []

        def tidy():
            while not done.wait(0.001):
                try:
                    store.tidy()
                except Exception as error:
                    problems.append(repr(error))

        def admit(name):
            for number in range(10):
                store.admit(ANN, f"{name} {number}", name.encode(), obligations=1, reserved=1)

        cleaner = threading.Thread(target=tidy)
        writers = [threading.Thread(target=admit, args=(name,)) for name in ("a", "b", "c")]
        [thread.start() for thread in (cleaner, *writers)]
        [thread.join() for thread in writers]
        done.set()
        cleaner.join()
        self.assertEqual(problems, [])
        self.assertEqual(len(store.list(ANN)), 30)
        for run in store.list(ANN):
            self.assertEqual(store.read(ANN, run, "input").decode(), run[0])

    def test_store_13_file_changed(self):
        for damage in (lambda path: path.write_bytes(b"candidatE"), Path.unlink):
            store = self.open()
            run = damage.__name__
            self.until("verified", store, run)
            files = (self.place / "files" / storage.folder(ANN, run)).iterdir()
            damage(next(path for path in files if path.read_bytes() == b"candidate"))
            self.refused("EVIDENCE_IDENTITY_MISMATCH", store.read, ANN, run, "candidate")
            self.refused("EVIDENCE_IDENTITY_MISMATCH", store.accept, ANN, run, store.status(ANN, run)["binding"])

    def test_store_14_unknown_kind(self):
        store = self.open()
        with self.assertRaises(Refused) as caught, store.file(ANN, "r1", "stderr", b"x"):
            pass
        self.assertEqual((caught.exception.code, self.files()), ("RETENTION_UNCONFIGURED", []))

    def test_store_15_second_coordinator(self):
        self.until("worker", self.open())
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.refused("locked", Store, self.place, self.containers, clock=self.clock)
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)

    def test_store_16_damaged_database(self):
        self.until("accepted", self.open())
        self.stores.pop().close()
        path = self.place / "db"
        good, size = path.read_bytes(), 4096
        damaged = {
            page: good[: page * size] + b"\xa5" * size + good[(page + 1) * size :] for page in range(len(good) // size)
        }
        # An index that disagrees with its table: SQLite raises no error, only the check reports it.
        pages = [good[start : start + size] for start in range(0, len(good), size)]
        indexes = [number for number, page in enumerate(pages) if page[0] == 10 and b"acme" in page]
        self.assertEqual(len(indexes), 3)
        for page in indexes:
            damaged[f"index {page}"] = good[: page * size] + good[page * size :].replace(b"acme", b"acmf", 1)
        damaged |= {"cut": good[: len(good) // 2], "empty": b"", "foreign key": None, "missing": None}
        for name, content in damaged.items():
            with self.subTest(name):
                path.write_bytes(good if content is None else content)
                if name == "foreign key":
                    self.edit("DELETE FROM run")
                if name == "missing":
                    path.unlink()
                before = path.read_bytes() if path.exists() else None
                self.refused("RECOVERY_BLOCKED", self.open)
                self.assertEqual((path.read_bytes() if path.exists() else None, len(self.files())), (before, 5))

    def test_store_16_damaged_while_running(self):
        store = self.open()
        self.until("admitted", store)
        path = self.place / "db"
        path.write_bytes(path.read_bytes()[:4096] + b"\xa5" * (path.stat().st_size - 4096))
        store.db.execute("PRAGMA shrink_memory")  # Until SQLite reads the page again, nobody can notice.
        for call in (store.dispatch, store.status, store.audit):
            self.refused("RECOVERY_BLOCKED", call, ANN, "r1")
        self.assertEqual(self.containers.running(), [])

    def test_store_16_containers_are_stopped_without_the_database(self):
        path = self.place / "db"
        for name in ("while running", "at the start"):
            store = self.open()
            self.until("worker", store, name)
            self.assertEqual(len(self.containers.running()), 1)
            good = path.read_bytes()
            path.write_bytes(good[:4096] + b"\xa5" * (len(good) - 4096))
            store.db.execute("PRAGMA shrink_memory")
            if name == "while running":
                self.refused("RECOVERY_BLOCKED", store.stop, ANN, name, "CANCELLED")
            else:
                self.refused("RECOVERY_BLOCKED", self.open)
            self.assertEqual(self.containers.running(), [])
            path.write_bytes(good)
            if name == "while running":  # The order still counts when the database can be read again.
                store.db.execute("PRAGMA shrink_memory")
                self.refused("AUDIT_UNAVAILABLE", store.worked, ANN, name, b"late", 1)
            self.stores.clear()
            store.close()

    def test_store_17_waiting_for_approval(self):
        for finish in (lambda store: store.tidy(), lambda store: self.open()):
            store, run = self.open(), f"run {finish.__code__.co_firstlineno} {finish.__code__.co_names}"
            self.until("verified", store, run)
            self.clock.now += 30 * DAY - 1
            finish(store)
            self.assertEqual(self.stores[0].status(ANN, run)["state"], "verifying")
            self.clock.now += 1
            binding = self.stores[0].status(ANN, run)["binding"]
            self.refused("expired", self.stores[0].accept, ANN, run, binding)
            finish(self.stores[0])
            status = self.stores[0].status(ANN, run)
            self.assertEqual((status["state"], status["reason"]), ("blocked", "APPROVAL_EXPIRED"))

    def test_store_18_admitted_twice(self):
        store = self.open()
        for number in range(20):
            run, answers, barrier = f"r{number}", [], threading.Barrier(2)

            def admit(content):
                barrier.wait()
                try:
                    store.admit(ANN, run, content, obligations=1, reserved=100)
                    answers.append("admitted")
                except Refused as refusal:
                    answers.append(refusal.code)

            threads = [threading.Thread(target=admit, args=(b"same",)) for _ in range(2)]
            [thread.start() for thread in threads]
            [thread.join() for thread in threads]
            self.assertEqual(sorted(answers), ["admitted", "state"])
            self.assertEqual((store.read(ANN, run, "input"), len(self.files())), (b"same", number + 1))
        store.dispatch(ANN, "r0")
        store = self.open()
        self.assertEqual((store.status(ANN, "r0")["reserved"], store.status(ANN, "r0")["used"]), (100, 100))
        self.refused("state", store.admit, ANN, "r0", b"same", obligations=1, reserved=100)

    def test_store_19_user_deletes(self):
        store = self.open()
        self.until("accepted", store, "done")
        self.until("worker", store, "active")
        self.until("accepted", store, caller=SAME_TENANT)
        receipt = store.delete(ANN)
        until = START + 180 * DAY
        stays = {"content": "deleted", "stays": "audit metadata", "readers": "members of the project", "until": until}
        self.assertEqual(receipt, {"active": stays, "done": stays})
        self.assertEqual(self.containers.running(), [])
        self.assertEqual(store.status(ANN, "active")["state"], "cancelled")
        self.refused("expired", store.read, ANN, "done", "candidate")
        self.assertEqual(len(self.files()), 5)  # Those of the other project.
        self.assertTrue(all(store.audit(ANN, run)[1] for run in ("active", "done")))
        self.assertEqual(store.delete(ANN), receipt)

    def test_store_19_approved_while_the_user_deletes(self):
        store = self.open()
        self.until("verified", store)
        binding, row, threads = store.status(ANN, "r1")["binding"], store.row, []

        def approve():
            with contextlib.suppress(Refused):
                store.accept(ANN, "r1", binding)

        def slow(*arguments):
            found = row(*arguments)
            if not threads:
                threads.append(threading.Thread(target=approve))
                threads[0].start()
                threads[0].join(0.2)
            return found

        with mock.patch.object(store, "row", slow):
            receipt = store.delete(ANN)
            threads[0].join()
        self.assertEqual((receipt["r1"]["content"], self.files()), ("deleted", []))
        self.assertEqual(store.status(ANN, "r1")["state"], "cancelled")

    def test_store_19_user_deletes_while_a_step_writes(self):
        store = self.open()
        self.until("worker", store)
        with store.file(ANN, "r1", "candidate", b"late"):
            self.assertEqual(store.delete(ANN)["r1"]["content"], "expired")
        self.assertEqual(self.files(), [])
        store.tidy()
        self.assertEqual(store.status(ANN, "r1")["content"], "deleted")


if __name__ == "__main__":
    unittest.main()
