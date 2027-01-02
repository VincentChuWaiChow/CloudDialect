#!/usr/bin/env python3
"""Cases STORE-20 to STORE-53: what the first report on UD-4 didn't cover. Synthetic data only.

Run against the first prototype, they show the defects. Its files are in commit 7c358cf.
"""

import contextlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import storage_prototype as storage
import test_storage_prototype as base
from storage_prototype import DAY, Refused, Store
from test_storage_prototype import ANN, OTHER_TENANT, SAME_TENANT, full_disk, stop_all

NOW = int(time.time()) + 3600  # Later than every store that is created during the tests.
ACTIVE_STEPS = ("admitted", "worker", "worked", "verifier", "verified")


def steps(store, run="r1", spent=20):
    """Like the older one, but the verifier uses another amount."""
    found, verified = base.steps(store, run), store.verified

    def other():
        stop_all(store)
        with mock.patch.object(store, "verified", lambda *given, **named: verified(*given, **named | {"spent": spent})):
            found["verified"]()

    return found | {"verified": other}


class Repairs(unittest.TestCase):
    until, files, edit, refused = (vars(base.Cases)[name] for name in ("until", "files", "edit", "refused"))

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.place, self.clock = self.root / "store", base.Clock(NOW)
        self.clock.elapsed = 0
        self.containers = base.Containers(self.root / "containers")
        storage.create(self.place)
        self.stores = []
        self.addCleanup(lambda: [store.close() for store in self.stores])

    def open(self, place=None, containers=None):
        """With the limit for clock changes that UD-4 proposes."""
        for store in self.stores:
            store.close()
        self.stores.clear()
        self.stores.append(Store(place or self.place, containers or self.containers, **self.time()))
        return self.stores[0]

    def time(self):
        """The wall clock, and the time that really passes. The first prototype didn't know the second."""
        known = "elapsed" in Store.__init__.__code__.co_varnames
        return {"clock": self.clock} | ({"elapsed": lambda: self.clock.elapsed} if known else {})

    def wait(self, seconds):
        self.clock.now += seconds
        self.clock.elapsed += seconds

    def wait_until(self, moment):
        self.wait(moment - self.clock.now)

    def again(self):
        """An empty store, and the first day once more."""
        for store in self.stores:
            store.close()
        self.stores.clear()
        self.clock.now = NOW
        shutil.rmtree(self.place)
        storage.create(self.place)

    def walk(self, store, days):
        """The daily pass, once a day, up to so many days after the beginning of the test."""
        while self.clock.now < NOW + days * DAY:
            self.wait_until(min(self.clock.now + DAY, NOW + days * DAY))
            store.tidy()

    def accept(self, store, run="r1", caller=ANN):
        store.accept(caller, run, store.status(caller, run)["binding"])

    def last(self, store, run="r1"):
        return store.audit(ANN, run)[0][-1]

    # Retention

    def test_store_20_no_run_stays_open(self):
        for last in ACTIVE_STEPS:
            with self.subTest(last):
                self.again()
                store = self.open()
                self.until(last, store)
                state = store.status(ANN, "r1")["state"]
                self.walk(store, 29)
                self.wait_until(NOW + 30 * DAY - 1)
                store.tidy()
                self.assertEqual(store.status(ANN, "r1")["state"], state)
                self.wait(1)
                store.tidy()
                status = store.status(ANN, "r1")
                self.assertEqual((status["state"], status["reason"]), ("blocked", "APPROVAL_EXPIRED"))
                self.assertEqual((self.containers.running(), store.audit(ANN, "r1")[1]), ([], True))
                self.walk(store, 59)
                self.wait_until(NOW + 60 * DAY - 1)
                store.tidy()
                self.assertEqual(store.read(ANN, "r1", "input"), b"input r1")
                self.wait(1)
                self.refused("expired", store.read, ANN, "r1", "input")  # Before the pass.
                store.tidy()
                self.assertEqual((self.files(), store.status(ANN, "r1")["content"]), ([], "deleted"))

    def test_store_20_no_step_after_the_deadline(self):
        store = self.open()
        for last in ACTIVE_STEPS:
            self.until(last, store, last)
        stop_all(store)
        self.walk(store, 29)
        self.wait_until(NOW + 30 * DAY)
        for run, call in (
            ("admitted", lambda: store.dispatch(ANN, "admitted")),
            ("worker", lambda: store.worked(ANN, "worker", b"late", 1)),
            ("worked", lambda: store.dispatch(ANN, "worked")),
            ("verifier", lambda: base.steps(store, "verifier")["verified"]()),
            ("verified", lambda: self.accept(store, "verified")),
        ):
            with self.subTest(run):
                self.refused("expired", call)
                self.assertEqual(self.last(store, run)["note"]["code"], "expired")
        self.assertEqual(self.containers.running(), [])

    def test_store_21_off_during_the_deadline(self):
        """The time that the program was off doesn't make the content of a run older than 60 days."""
        self.until("worked", self.open())
        self.clock.now = NOW + 45 * DAY
        self.stores.pop().close()
        storage.confirm_time(self.place, self.clock.now)
        store = self.open()
        self.assertEqual((store.status(ANN, "r1")["state"], len(self.files())), ("blocked", 2))
        self.walk(store, 59)
        self.assertEqual(len(self.files()), 2)
        self.walk(store, 60)
        self.assertEqual(self.files(), [])

    def test_store_22_deletion_that_fails_halfway(self):
        store, unlink, failed = self.open(), os.unlink, []
        self.until("accepted", store)
        self.until("accepted", store, "r2")
        self.walk(store, 29)
        self.wait_until(NOW + 30 * DAY)
        directory = storage.folder(ANN, "r1")

        def fails_at_the_second(path, *arguments, **options):
            handle = options.get("dir_fd")
            where = os.readlink(f"/proc/self/fd/{handle}") if handle is not None else str(path)
            if directory in where:
                failed.append(path)
                if len(failed) > 1:
                    raise PermissionError(1, "Operation not permitted")
            unlink(path, *arguments, **options)

        with mock.patch.object(os, "unlink", fails_at_the_second):
            store.tidy()
        self.assertEqual([store.status(ANN, run)["content"] for run in ("r1", "r2")], ["expired", "deleted"])
        self.assertGreater(len(self.files()), 0)
        self.refused("expired", store.read, ANN, "r1", "input")
        store = self.open()
        self.assertEqual((store.status(ANN, "r1")["content"], self.files()), ("deleted", []))
        self.assertEqual([event["step"] for event in store.audit(ANN, "r1")[0]].count("deleted"), 1)

    def test_store_22_audit_stays_as_long_as_the_content(self):
        store = self.open()
        self.until("accepted", store)
        with mock.patch.object(os, "unlink", side_effect=PermissionError(1, "Operation not permitted")):
            self.walk(store, 181)
            self.assertEqual(len(store.everything()), 1)
        store.tidy()
        self.assertEqual((store.everything(), self.files()), ([], []))

    def test_store_22_one_run_that_fails_does_not_stop_the_pass(self):
        store, step = self.open(), Store.step
        for run in ("r1", "r2"):
            self.until("accepted", store, run)
        self.walk(store, 29)
        self.wait_until(NOW + 30 * DAY)

        def fails(who, run, *arguments, **options):
            if run == "r1":
                raise Refused("AUDIT_UNAVAILABLE")
            step(store, who, run, *arguments, **options)

        with mock.patch.object(store, "step", fails):
            self.refused("AUDIT_UNAVAILABLE", store.tidy)
        self.assertEqual([store.status(ANN, run)["content"] for run in ("r1", "r2")], ["kept", "deleted"])

    def test_store_23_clock_far_ahead(self):
        for days in (31, 181, 3650):
            for restart in (False, True):
                with self.subTest(days=days, restart=restart):
                    self.again()
                    store, run = self.open(), f"{days} {restart}"
                    self.until("accepted", store, run)
                    self.until("worker", store, run + " active")
                    files, rows = len(self.files()), len(store.everything())
                    self.clock.now += days * DAY
                    if restart:
                        self.refused("CLOCK_UNCONFIRMED", self.open)
                    else:
                        self.refused("CLOCK_UNCONFIRMED", store.tidy)
                        self.refused("CLOCK_UNCONFIRMED", store.read, ANN, run, "input")
                        self.refused("CLOCK_UNCONFIRMED", store.admit, ANN, run + " new", b"x", 1, 1)
                        self.refused("CLOCK_UNCONFIRMED", store.delete, ANN)
                        self.refused("CLOCK_UNCONFIRMED", store.stop, ANN, run + " active", "CANCELLED")
                    self.assertEqual(self.containers.running(), [])
                    self.clock.now = NOW
                    store = self.open()
                    self.assertEqual((len(self.files()), len(store.everything())), (files, rows))
                    self.assertEqual(store.read(ANN, run, "input"), b"input " + run.encode())

    def test_store_23_limits_of_a_clock_change(self):
        """At a start the program may have been off for a week. While it runs, the clock has to follow the time."""
        hour, week = storage.CLOCK_HOURS * 3600, storage.OFF_DAYS * DAY
        for restart, change, fine in (
            (True, week, True), (True, week + 1, False), (True, -hour, True), (True, -hour - 1, False),
            (False, hour, True), (False, hour + 1, False), (False, -hour, True), (False, -hour - 1, False),
        ):
            with self.subTest(restart=restart, change=change):
                self.again()
                self.wait(0)
                self.open().tidy()
                self.wait(3 * DAY)
                self.stores[0].tidy()
                self.clock.now += change
                call = self.open if restart else self.stores[0].tidy
                if fine:
                    call()
                else:
                    self.refused("CLOCK_UNCONFIRMED", call)
                    self.stores[0].close() if self.stores else None
                    storage.confirm_time(self.place, self.clock.now)
                    self.open()

    def test_store_23_many_small_changes(self):
        """Each is allowed alone. Together they would delete the content on the first day."""
        store = self.open()
        self.until("accepted", store)
        with self.assertRaises(Refused) as caught:
            for _ in range(24 * 31 * 2):
                self.clock.now += 1800
                store.list(ANN)
        self.assertEqual((caught.exception.code, len(self.files())), ("CLOCK_UNCONFIRMED", 5))

    def test_store_23_clock_without_an_answer(self):
        store = self.open()
        self.until("worker", store)
        for answer in (float("nan"), float("inf"), None, OSError("no clock")):
            with mock.patch.object(store, "clock", mock.Mock(side_effect=[answer] * 9)):
                self.refused("CLOCK_UNCONFIRMED", store.tidy)
        with mock.patch.object(store, "clock", side_effect=OSError("no clock")):
            self.refused("CLOCK_UNCONFIRMED", store.stop, ANN, "r1", "CANCELLED")
        self.assertEqual(self.containers.running(), [])

    def test_store_23_confirming_the_time(self):
        self.until("accepted", self.open())
        self.refused("locked", storage.confirm_time, self.place, NOW)
        self.stores.pop().close()
        db = self.place / "db"
        db.rename(self.root / "db")
        self.refused("RECOVERY_BLOCKED", storage.confirm_time, self.place, NOW)
        self.assertFalse(db.exists())
        db.symlink_to(self.root / "db")
        self.refused("RECOVERY_BLOCKED", storage.confirm_time, self.place, NOW)

    def test_store_24_clock_goes_back(self):
        store = self.open()
        self.until("accepted", store)
        self.walk(store, 29)
        self.wait_until(NOW + 30 * DAY)
        self.refused("expired", store.read, ANN, "r1", "input")
        self.clock.now -= 1800
        self.refused("expired", store.read, ANN, "r1", "input")
        store.tidy()
        self.assertEqual(len(self.files()), 5)  # Nothing is deleted before the clock itself says so.
        self.until("admitted", store, "r2")
        self.clock.now -= 1800
        self.refused("expired", self.open().read, ANN, "r1", "input")
        times = [event["time"] for event in self.stores[0].audit(ANN, "r2")[0]]
        self.assertEqual(times, sorted(times))

    def test_store_24_time_of_the_last_step_counts_at_a_start(self):
        store = self.open()
        self.until("admitted", store)
        self.wait(DAY // 2)
        store.dispatch(ANN, "r1")
        self.clock.now -= DAY // 2
        self.refused("CLOCK_UNCONFIRMED", self.open)

    def test_store_24_time_in_the_database_changed(self):
        self.until("accepted", self.open())
        for days in (-3650, 1, 7, 31, 3650):
            self.edit("UPDATE store SET seen = ?", NOW + days * DAY)
            self.refused("CLOCK_UNCONFIRMED", self.open)
            self.assertEqual(len(self.files()), 5)

    def test_store_24_runs_from_the_future(self):
        """The clock was wrong and confirmed. After the correction the dates can't be believed."""
        self.clock.now = NOW + 365 * DAY
        storage.confirm_time(self.place, self.clock.now)
        self.until("accepted", self.open())
        self.until("verified", self.stores[0], "r2")
        self.until("accepted", self.stores[0], "r3")
        self.edit("UPDATE run SET used = 1 WHERE run = 'r3'")
        self.stores[0].tidy()  # Found and noted, but with a date from the future.
        self.stores.pop().close()
        self.clock.now = NOW
        storage.confirm_time(self.place, NOW)
        store = self.open()
        for run in ("r1", "r2", "r3"):
            last = self.last(store, run)["run"]
            self.assertEqual((last["reason"], last["ended"]), ("RECOVERY_BLOCKED", NOW))
        self.walk(store, 30)
        self.assertEqual(self.files(), [])

    def test_store_25_changed_dates(self):
        """Nothing is deleted because of a date that doesn't match the audit."""
        for statement in (
            *(f"UPDATE run SET ended = ended + {days * DAY}" for days in (-31, -179, -181, -3650, 3650)),
            f"UPDATE run SET admitted = admitted - {61 * DAY}",
            "UPDATE run SET ended = 0",
            "UPDATE run SET content = 'expired'",
            "UPDATE run SET content = 'deleted'",
        ):
            for events in ("", "DELETE FROM event"):
                with self.subTest(statement, events=events):
                    self.again()
                    self.until("accepted", self.open())
                    self.walk(self.stores[0], 10)
                    self.edit(statement)
                    if events:
                        self.edit(events)
                    store = self.open()
                    self.assertEqual((store.list(ANN), len(self.files())), (["r1"], 5))
                    self.assertEqual(self.last(store)["run"]["reason"], "RECOVERY_BLOCKED")
                    # From here the periods count from the day on which the change was found.
                    self.walk(store, 39)
                    self.assertEqual(len(self.files()), 5)
                    self.walk(store, 40)
                    self.assertEqual(self.files(), [])
                    self.walk(store, 189)
                    self.assertEqual((store.list(ANN), store.audit(ANN, "r1")[1]), (["r1"], False))
                    self.refused("RECOVERY_BLOCKED", store.status, ANN, "r1")
                    self.walk(store, 190)
                    self.assertEqual(store.everything(), [])

    def test_store_25_changed_again_after_it_was_found(self):
        self.until("accepted", self.open())
        for days in (1, 2):
            self.edit("UPDATE run SET ended = ended - ?", 181 * DAY)
            self.wait_until(NOW + days * DAY)
            store = self.open()
            self.assertEqual((store.list(ANN), len(self.files())), (["r1"], 5))
            self.assertEqual(self.last(store)["run"]["ended"], NOW + days * DAY)

    def test_store_25_user_deletes_a_changed_run(self):
        store = self.open()
        self.until("accepted", store)
        self.assertEqual(store.list(ANN), ["r1"])
        self.edit("UPDATE run SET ended = ended - ?, state = 'x'", 181 * DAY)
        self.assertEqual(store.list(ANN), ["r1"])
        self.assertFalse(store.audit(ANN, "r1")[1])
        receipt = store.delete(ANN)
        self.assertEqual((list(receipt), receipt["r1"]["content"], self.files()), (["r1"], "deleted", []))
        self.assertFalse(store.audit(ANN, "r1")[1])

    def test_store_25_changed_again_with_its_last_event(self):
        """Without its number and hash, the note that a change was found proves nothing."""
        self.until("accepted", self.open())
        self.edit("UPDATE run SET used = 1")
        store = self.open()
        body = self.last(store)
        body["run"]["ended"] -= 31 * DAY
        self.edit("UPDATE event SET body = ? WHERE number = ?", storage.text(body), body["number"])
        self.edit("UPDATE run SET ended = ?", body["run"]["ended"])
        store.tidy()
        self.assertEqual(len(self.files()), 5)

    def test_store_43_changes_that_would_delete_files(self):
        """Content goes at its deadline, not because a row about it is missing or different."""
        for last, count, statement in (
            ("verified", 5, "UPDATE run SET content = 'expired'"),
            ("worker", 1, "UPDATE run SET content = 'deleted'"),
            ("accepted", 5, "DELETE FROM file"),
            ("accepted", 5, "UPDATE file SET name = 'x' WHERE kind = 'evidence'"),
            ("accepted", 5, "UPDATE file SET name = replace(name, 'a', 'b')"),
            ("accepted", 5, "UPDATE run SET run = 'r9'"),
            ("admitted", 1, "UPDATE run SET run = 'r9'"),
        ):
            for finish in ("pass", "start", "admit", "full disk"):
                with self.subTest(statement, finish=finish):
                    self.again()
                    store = self.open()
                    self.until(last, store)
                    self.edit(statement)
                    with contextlib.suppress(Refused):
                        if finish == "pass":
                            store.tidy()
                        elif finish == "start":
                            self.open()
                        elif finish == "admit":
                            store.admit(ANN, "r1", b"x", 1, 1)
                        else:
                            with full_disk():
                                store.tidy()
                    self.assertGreaterEqual(len(self.files()), count)

    def test_store_43_change_put_back_after_it_was_found(self):
        for find in (lambda store: store.status(ANN, "r1"), lambda store: store.accept(ANN, "r1", binding),
                     lambda store: store.read(ANN, "r1", "input")):
            self.again()
            store = self.open()
            self.until("verified", store)
            binding = store.status(ANN, "r1")["binding"]
            self.edit("UPDATE run SET used = 0")
            self.refused("RECOVERY_BLOCKED", find, store)
            with contextlib.suppress(AssertionError):
                self.edit("UPDATE run SET used = 50 WHERE used = 0")
            self.refused("RECOVERY_BLOCKED", store.accept, ANN, "r1", binding)
            self.assertFalse(store.audit(ANN, "r1")[1])

    def test_store_43_changed_run_with_a_container(self):
        for finish in ("tidy", "delete"):
            self.again()
            store = self.open()
            self.until("worker", store)
            self.edit("UPDATE run SET ended = 1")
            store.tidy() if finish == "tidy" else store.delete(ANN)
            self.assertEqual(self.containers.running(), [])

    def test_store_43_change_whose_end_failed(self):
        store, step = self.open(), Store.step
        self.until("worker", store)
        self.edit("UPDATE run SET admitted = admitted + ?", 9999 * DAY)

        def fails(who, run, name, *arguments):
            if name == "ended":
                raise Refused("AUDIT_UNAVAILABLE")
            step(store, who, run, name, *arguments)

        with mock.patch.object(store, "step", fails):
            self.refused("AUDIT_UNAVAILABLE", store.tidy)
        store.tidy()
        self.assertEqual(self.last(store)["run"]["state"], "blocked")

    def test_store_43_charge_of_a_changed_run(self):
        for statement in ("reserved = 1, used = 0", "reserved = -9, used = -9", "used = 0"):
            for spent, charge in ((30, 100), (250, 250)):
                with self.subTest(statement, spent=spent):
                    self.again()
                    store = self.open()
                    self.until("worker", store)
                    stop_all(store)
                    store.worked(ANN, "r1", b"candidate", spent)
                    self.edit(f"UPDATE run SET {statement}")
                    self.assertEqual(self.last(self.open())["run"]["used"], charge)

    def test_store_44_trigger(self):
        """The database does only what the core tells it."""
        self.until("accepted", self.open())
        self.stores.pop().close()
        with contextlib.closing(sqlite3.connect(self.place / "db")) as db:
            db.executescript("CREATE TRIGGER t AFTER UPDATE ON store BEGIN DELETE FROM run; UPDATE store SET runs = 0; END")
        self.refused("RECOVERY_BLOCKED", self.open)
        self.assertEqual(len(self.files()), 5)

    def test_store_44_event_that_cannot_be_read(self):
        store = self.open()
        self.until("worker", store)
        self.until("worker", store, "r2")
        self.edit("UPDATE event SET body = ? WHERE run = 'r1' AND number = 1", "[" * 200_000)
        store.stop(ANN, "r1", "CANCELLED")
        self.assertEqual(len(self.containers.running()), 1)
        self.assertEqual(self.open().status(ANN, "r2")["state"], "blocked")

    # Boundaries of the store

    def test_store_26_unexpected_entries(self):
        outside = self.root / "outside"
        (outside / "inner").mkdir(parents=True)
        (outside / "precious").write_text("x")
        (outside / ("a" * 32)).write_text("looks like a file of the core")
        store = self.open()
        self.until("accepted", store)
        self.until("accepted", store, "r2")
        files, own = self.place / "files", self.place / "files" / storage.folder(ANN, "r1")
        (files / "plain").write_text("x")
        (files / "directory").mkdir()
        (files / "directory" / "note").write_text("x")
        (files / "link").symlink_to(outside)
        (files / ("b" * 64)).symlink_to(outside)
        (own / "sub").mkdir()
        (own / "sub" / "note").write_text("x")
        (own / "note").write_text("x")
        (own / ("c" * 32)).symlink_to(outside / "precious")
        os.mkfifo(own / ("d" * 32))
        self.walk(store, 31)
        # Something is left in the directory of r1, and it may be content. So the core doesn't say "deleted".
        self.assertEqual([store.status(ANN, run)["content"] for run in ("r1", "r2")], ["expired", "deleted"])
        self.assertEqual(sorted(os.listdir(outside)), ["a" * 32, "inner", "precious"])
        left = sorted(str(path.relative_to(files)) for path in files.rglob("*"))
        name = own.name
        self.assertEqual(left, sorted(["plain", "directory", "directory/note", "link", "b" * 64, name, f"{name}/sub",
                                       f"{name}/sub/note", f"{name}/note", f"{name}/{'c' * 32}", f"{name}/{'d' * 32}"]))
        self.assertEqual(store.unexpected, {"plain", "directory", "link", "b" * 64, f"{name}/sub", f"{name}/note",
                                            f"{name}/{'c' * 32}", f"{name}/{'d' * 32}"})
        for path in (own / "sub" / "note", own / "note", own / ("c" * 32), own / ("d" * 32)):
            path.unlink()
        (own / "sub").rmdir()
        store.tidy()
        self.assertEqual(store.status(ANN, "r1")["content"], "deleted")
        self.assertEqual(store.unexpected, {"plain", "directory", "link", "b" * 64})

    def test_store_26_content_that_was_moved(self):
        """The audit says which files weren't there when the core deleted the content."""
        store = self.open()
        for run in ("r1", "r2"):
            self.until("accepted", store, run)
        files = self.place / "files"
        own = files / storage.folder(ANN, "r1")
        next(path for path in own.iterdir() if path.read_bytes() == b"candidate").rename(own / "candidate.bak")
        (files / storage.folder(ANN, "r2")).rename(files / "saved")
        receipt = store.delete(ANN)
        self.assertEqual([receipt[run]["content"] for run in ("r1", "r2")], ["expired", "deleted"])
        missing = [[event["note"]["missing"] for event in store.audit(ANN, run)[0] if event["step"] == "expired"]
                   for run in ("r1", "r2")]
        self.assertEqual(missing, [[["candidate"]], [sorted(storage.KINDS)]])
        store.tidy()
        self.assertEqual(store.unexpected, {"saved", f"{own.name}/candidate.bak"})

    def test_store_26_entry_that_vanishes(self):
        store, is_file, seen = self.open(), storage.is_file, []
        self.until("accepted", store)

        def vanishes(name, inside):
            seen.append(name)
            if len(seen) == 1:
                raise FileNotFoundError(name)
            return is_file(name, inside)

        with mock.patch.object(storage, "is_file", vanishes):
            store.delete(ANN)
        self.assertEqual((store.status(ANN, "r1")["content"], len(self.files())), ("expired", 1))
        store.tidy()
        self.assertEqual((store.status(ANN, "r1")["content"], self.files()), ("deleted", []))

    def test_store_26_content_without_a_run(self):
        """A crash leaves at most one file of a run that isn't there. More of them come from somewhere else."""
        store = self.open()
        self.until("accepted", store)
        copy = self.place / "files" / ("e" * 64)
        shutil.copytree(self.place / "files" / storage.folder(ANN, "r1"), copy)
        store.tidy()
        self.assertEqual((len(os.listdir(copy)), store.unexpected), (5, {copy.name}))

    def test_store_26_links_instead_of_files(self):
        store, outside = self.open(), self.root / "outside"
        outside.mkdir()
        self.until("verified", store)
        own = self.place / "files" / storage.folder(ANN, "r1")
        name = next(path.name for path in own.iterdir() if path.read_bytes() == b"candidate")
        (own / name).rename(outside / name)
        (own / name).symlink_to(outside / name)
        self.refused("EVIDENCE_IDENTITY_MISMATCH", store.read, ANN, "r1", "candidate")
        self.refused("EVIDENCE_IDENTITY_MISMATCH", self.accept, store)
        (own / name).unlink()
        os.mkfifo(own / name)  # Reading it would wait forever.
        self.refused("EVIDENCE_IDENTITY_MISMATCH", store.read, ANN, "r1", "candidate")
        writer = os.open(own / name, os.O_RDWR)
        self.addCleanup(os.close, writer)
        self.refused("EVIDENCE_IDENTITY_MISMATCH", store.read, ANN, "r1", "candidate")
        # The directory of a run that is about to be admitted leads out of the store.
        (self.place / "files" / storage.folder(ANN, "r2")).symlink_to(outside)
        self.refused("AUDIT_UNAVAILABLE", store.admit, ANN, "r2", b"x", 1, 1)
        self.assertEqual(os.listdir(outside), [name])

    def test_store_27_two_stores_on_one_machine(self):
        first = self.open()
        self.until("worker", first)
        other = self.root / "other"
        storage.create(other)
        second = Store(other, self.containers, **self.time())
        self.addCleanup(second.close)
        self.assertEqual(len(self.containers.running()), 1)
        self.until("worker", second)  # The same tenant, project and run.
        self.assertEqual(len(self.containers.running()), 2)
        second.stop(ANN, "r1", "CANCELLED")
        self.assertEqual(self.containers.running(), [first.status(ANN, "r1")["container"]])
        self.open()  # Its own left-over container still goes.
        self.assertEqual(self.containers.running(), [])

    def test_store_28_wrong_place(self):
        self.until("worker", self.open())
        self.stores.pop().close()
        before = {path.name: path.read_bytes() for path in self.files()}
        for name in ("db", "files", "id"):
            with self.subTest(name):
                real = self.place / name
                real.rename(self.root / name)
                self.refused("RECOVERY_BLOCKED", self.open)
                self.assertFalse(real.exists())
                real.symlink_to(self.root / name)
                self.refused("RECOVERY_BLOCKED", self.open)
                real.unlink()
                (self.root / name).rename(real)
        for mode in (0o750, 0o701, 0o777):
            self.place.chmod(mode)
            self.refused("RECOVERY_BLOCKED", self.open)
        self.place.chmod(0o700)
        self.open()
        self.assertEqual({path.name: path.read_bytes() for path in self.files()}, before)

    def test_store_28_owner_and_modes(self):
        self.until("accepted", self.open())
        found = {path: path.stat().st_mode & 0o777 for path in self.place.rglob("*") if path.name != "db"}
        self.assertEqual({(path.is_dir(), mode) for path, mode in found.items()}, {(True, 0o700), (False, 0o600)})
        with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            self.refused("RECOVERY_BLOCKED", self.open)

    def test_store_28_second_coordinator_after_a_change_of_the_files(self):
        self.until("worker", self.open())
        identity = self.place / "id"
        content = identity.read_bytes()
        identity.unlink()
        self.refused("locked", Store, self.place, self.containers, **self.time())
        identity.write_bytes(content)  # The same content in a new file.
        self.refused("locked", Store, self.place, self.containers, **self.time())
        self.assertEqual(len(self.containers.running()), 1)

    def test_store_45_parts_of_another_store(self):
        self.until("worker", self.open())
        other, copy = self.root / "other", self.root / "copy"
        storage.create(other)
        shutil.copytree(self.place, copy)
        with self.assertRaises(Refused) as caught:
            Store(copy, self.containers, **self.time())
        self.assertEqual((caught.exception.code, len(self.containers.running())), ("RECOVERY_BLOCKED", 1))
        db, own = self.place / "db", self.root / "own"
        self.stores.pop().close()
        db.rename(own)
        shutil.copy(other / "db", db)
        self.refused("RECOVERY_BLOCKED", self.open)
        db.unlink()
        os.link(other / "db", db)
        self.refused("RECOVERY_BLOCKED", self.open)
        db.unlink()
        own.rename(db)
        os.link(db, own)  # Somebody else could write it under its other name.
        self.refused("RECOVERY_BLOCKED", self.open)
        own.unlink()
        os.mkfifo(self.place / "db-journal")  # SQLite would wait for it forever.
        self.refused("RECOVERY_BLOCKED", self.open)
        (self.place / "db-journal").unlink()
        self.open()
        self.assertEqual(len(self.files()), 1)

    # Cleanup

    def test_store_29_no_step_while_a_container_runs(self):
        store = self.open()
        steps = base.steps(store)
        with mock.patch.object(base, "stop_all"):
            steps["admitted"]()
            for start, finish in (("worker", "worked"), ("verifier", "verified")):
                steps[start]()
                self.refused("CLEANUP_UNCONFIRMED", steps[finish])
                with mock.patch.object(self.containers, "running", side_effect=OSError("no answer")):
                    self.refused("CLEANUP_UNCONFIRMED", steps[finish])
                self.assertEqual(self.last(store)["note"], {"step": finish, "code": "CLEANUP_UNCONFIRMED"})
                self.assertNotEqual(store.status(ANN, "r1")["container"], None)
                stop_all(store)
                steps[finish]()
            for role in ("worker", "verifier"):  # It came back after the last check.
                name = store.name(ANN, "r1", role)
                self.containers.create(name)
                self.refused("CLEANUP_UNCONFIRMED", steps["accepted"])
                self.containers.stop(name)
            with mock.patch.object(self.containers, "running", side_effect=OSError("no answer")):
                self.refused("CLEANUP_UNCONFIRMED", steps["accepted"])
            steps["accepted"]()

    def test_store_30_stop_without_an_answer(self):
        """An error, or "stopped" for a container that still runs, isn't a confirmed cleanup."""
        for number, stop in enumerate((mock.Mock(side_effect=OSError("no answer")), mock.Mock(return_value=True))):
            with self.subTest(number):
                store, run = self.open(), f"r{number}"
                self.until("worker", store, run)
                with mock.patch.object(self.containers, "stop", stop):
                    store.stop(ANN, run, "CANCELLED")
                status = store.status(ANN, run)
                self.assertEqual((status["state"], status["reason"]), ("blocked", "CLEANUP_UNCONFIRMED"))
                self.assertEqual(status["used"], status["reserved"])
                with mock.patch.object(self.containers, "stop", stop):
                    self.open()
                self.assertEqual(self.stores[0].status(ANN, run)["state"], "blocked")
        self.stores.pop().close()
        with mock.patch.object(self.containers, "running", side_effect=OSError("no answer")):
            self.refused("CLEANUP_UNCONFIRMED", self.open)

    def test_store_30_stop_without_storage(self):
        store = self.open()
        self.until("worker", store)
        with full_disk():
            self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "r1", "REVOKED")
        self.assertEqual(self.containers.running(), [])
        self.refused("AUDIT_UNAVAILABLE", store.worked, ANN, "r1", b"candidate", 1)

    def test_store_31_container_that_cannot_be_created(self):
        store = self.open()
        self.until("admitted", store)

        def create(name):
            type(self.containers).create(self.containers, name)
            raise OSError("no answer")  # But it runs.

        with mock.patch.object(self.containers, "create", create):
            self.refused("ISOLATION_UNAVAILABLE", store.dispatch, ANN, "r1")
        status = store.status(ANN, "r1")
        self.assertEqual((status["state"], status["reason"]), ("blocked", "ACCOUNTING_UNKNOWN"))
        self.assertEqual((status["used"], self.containers.running()), (100, []))

    def test_store_46_answers_that_are_no_list_of_names(self):
        store = self.open()
        self.until("worker", store)
        name = self.containers.running()[0]
        for answer in ("", name, {}, b"", None, 0, (), [None], [""], [name.encode()], ["/" + name], {name: 1}):
            with self.subTest(answer), mock.patch.object(self.containers, "running", return_value=answer):
                self.refused("CLEANUP_UNCONFIRMED", store.worked, ANN, "r1", b"candidate", 1)
        with mock.patch.object(self.containers, "running", return_value=""):
            self.refused("CLEANUP_UNCONFIRMED", self.open)

    def test_store_46_stop_does_not_wait_for_other_work(self):
        store, busy, done = self.open(), threading.Event(), threading.Event()
        self.until("worker", store)

        def other_work():
            with store.guard:
                busy.set()
                done.wait(10)

        threads = [threading.Thread(target=other_work), threading.Thread(target=store.stop, args=(ANN, "r1", "CANCELLED"))]
        threads[0].start()
        busy.wait()
        threads[1].start()
        for _ in range(100):
            if not self.containers.running():
                break
            time.sleep(0.02)
        running = self.containers.running()
        done.set()
        [thread.join() for thread in threads]
        self.assertEqual((running, store.status(ANN, "r1")["state"]), ([], "cancelled"))

    def test_store_46_every_container_stops_without_storage(self):
        for order in ("delete", "tidy"):
            self.again()
            store = self.open()
            for run in ("r1", "r2", "r3"):
                self.until("worker", store, run)
            if order == "tidy":
                self.wait(30 * DAY)
            with full_disk():
                self.refused("AUDIT_UNAVAILABLE", *((store.delete, ANN) if order == "delete" else (store.tidy,)))
            self.assertEqual(self.containers.running(), [])

    def test_store_46_unconfirmed_cleanup_is_charged_and_tried_again(self):
        store = self.open()
        self.until("worker", store)
        with mock.patch.object(self.containers, "stop", return_value=False):
            store.stop(ANN, "r1", "CANCELLED", spent=0)
        self.assertEqual((store.status(ANN, "r1")["used"], len(self.containers.running())), (100, 1))
        self.until("worker", store, "r2")
        store.tidy()
        self.assertEqual(self.containers.running(), [store.status(ANN, "r2")["container"]])
        # A container that appears late, for a run that has ended.
        self.containers.create(store.name(ANN, "r1", "verifier"))
        store.tidy()
        self.assertEqual(self.containers.running(), [store.status(ANN, "r2")["container"]])

    # Budget

    def test_store_32_limits_of_the_budget(self):
        store = self.open()
        for used, dispatch in ((99, True), (100, False), (101, False)):
            with self.subTest("dispatch", used=used):
                run = f"dispatch {used}"
                self.until("worker", store, run)
                stop_all(store)
                store.worked(ANN, run, b"candidate", spent=used)
                if dispatch:
                    store.dispatch(ANN, run)
                else:
                    self.refused("BUDGET_EXHAUSTED", store.dispatch, ANN, run)
                    self.assertEqual(self.last(store, run)["note"]["code"], "BUDGET_EXHAUSTED")
                self.assertEqual(len(self.containers.running()), int(dispatch))
                stop_all(store)
        for spent, accepted in ((69, True), (70, True), (71, False)):  # 30 are used by the worker.
            with self.subTest("accept", spent=spent):
                run = f"accept {spent}"
                self.until("verifier", store, run)
                steps(store, run, spent)["verified"]()
                if accepted:
                    self.accept(store, run)
                else:
                    self.refused("BUDGET_EXHAUSTED", self.accept, store, run)
                self.assertEqual(store.status(ANN, run)["used"], 30 + spent)

    def test_store_33_use_that_is_no_amount(self):
        store = self.open()
        for number, spent in enumerate((-1, -(2**70), 2**70, 1.5, True, None, "1", float("nan"))):
            with self.subTest(spent):
                run = f"r{number}"
                self.until("worker", store, run)
                stop_all(store)
                # Unknown use is the whole reservation, and a second report can't replace the first.
                self.refused("ACCOUNTING_UNKNOWN", store.worked, ANN, run, b"candidate", spent)
                self.refused("state", store.worked, ANN, run, b"candidate", 0)
                self.assertEqual([event["note"]["code"] for event in store.audit(ANN, run)[0] if "note" in event],
                                 ["ACCOUNTING_UNKNOWN"])
                self.until("verifier", store, run + " verifier")
                self.refused("ACCOUNTING_UNKNOWN", steps(store, run + " verifier", spent)["verified"])
                for name in (run, run + " verifier"):
                    status = store.status(ANN, name)
                    self.assertEqual((status["reason"], status["used"]), ("ACCOUNTING_UNKNOWN", 100))
                self.until("worker", store, run + " stop")
                if spent is not None:
                    store.stop(ANN, run + " stop", "CANCELLED", spent=spent)
                    self.assertEqual(store.status(ANN, run + " stop")["used"], 100)
        for reserved in (0, -1, 2**70, 1.5, True):
            self.refused("BUDGET_UNCONFIGURED", store.admit, ANN, "new", b"x", 1, reserved)
        self.until("verified", store, "waiting")
        store.stop(ANN, "waiting", "CANCELLED", spent=-50)
        self.assertEqual(store.status(ANN, "waiting")["used"], 100)

    def test_store_33_unknown_use_never_lowers_the_sum(self):
        store = self.open()
        self.until("worker", store)
        stop_all(store)
        store.worked(ANN, "r1", b"candidate", spent=250)
        store.stop(ANN, "r1", "CANCELLED", spent=-1)
        self.assertEqual(store.status(ANN, "r1")["used"], 250)
        self.until("verifier", store, "r2")
        with mock.patch.object(storage, "amount", return_value=True), mock.patch.object(store, "stop"):
            self.refused("ACCOUNTING_UNKNOWN", steps(store, "r2", -20)["verified"])

    # Audit

    def test_store_34_refusals_are_recorded(self):
        store = self.open()
        self.until("verified", store)
        self.refused("EVIDENCE_IDENTITY_MISMATCH", store.accept, ANN, "r1", "0" * 64)
        store.policy = "newer"
        self.refused("EVIDENCE_IDENTITY_MISMATCH", self.accept, store)
        store.policy = "policy 1"
        events, sound = store.audit(ANN, "r1")
        self.assertEqual([event["step"] for event in events[-2:]], ["verified", "refused"])
        for event in events[-1:]:  # The second one has the same reason.
            self.assertEqual(event["note"], {"step": "accepted", "code": "EVIDENCE_IDENTITY_MISMATCH"})
            self.assertEqual((event["actor"], event["time"], event["run"]["policy"]), ("ann", NOW, "policy 1"))
        self.assertEqual((sound, store.status(ANN, "r1")["state"]), (True, "verifying"))
        self.accept(store)  # A refusal changes nothing that an approval is for.

    def test_store_35_whole_run_removed_or_added(self):
        remove = "DELETE FROM event WHERE run = 'r1'", "DELETE FROM file WHERE run = 'r1'", "DELETE FROM run WHERE run = 'r1'"
        add = ("INSERT INTO run SELECT tenant, project, 'r9', state, reason, policy, container, obligations, results, "
               "approver, reserved, used, admitted, ended, content, events, head FROM run WHERE run = 'r1'",)
        store = self.open()
        self.until("accepted", store)
        self.until("accepted", store, "r2")
        self.stores.pop().close()
        clean = (self.place / "db").read_bytes()
        for name, statements in (("removed", remove), ("added", add)):
            with self.subTest(name):
                (self.place / "db").write_bytes(clean)
                for statement in statements:
                    self.edit(statement)
                before = (self.place / "db").read_bytes()
                self.refused("RECOVERY_BLOCKED", self.open)
                self.assertEqual(((self.place / "db").read_bytes(), len(self.files())), (before, 10))
        (self.place / "db").write_bytes(clean)
        store = self.open()
        for statement in remove:
            self.edit(statement)
        self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(len(self.files()), 10)

    def test_store_36_what_the_audit_cannot_find(self):
        """Limits: the hashes have no key, so whoever may write the database can make it fit again."""
        store = self.open()
        self.until("accepted", store)
        self.until("accepted", store, "r2")
        for statement in ("DELETE FROM event WHERE run = 'r1'", "DELETE FROM file WHERE run = 'r1'",
                          "DELETE FROM run WHERE run = 'r1'", "UPDATE store SET runs = 1"):
            self.edit(statement)
        self.assertEqual((self.open().list(ANN), len(self.files())), (["r2"], 10))  # Its files stay.
        body = self.last(self.stores[0], "r2")
        body["actor"] = "eve"
        self.edit("UPDATE event SET body = ? WHERE number = 6", storage.text(body))
        self.edit("UPDATE run SET head = ?", storage.sha256(storage.text(body).encode()))
        self.assertTrue(self.open().audit(ANN, "r2")[1])
        # A run goes one step back. That needs no hash at all: the event that is removed holds the older one.
        store = self.stores[0]
        self.until("verified", store, "r3")
        before = store.row(ANN, "r3")
        store.stop(ANN, "r3", "REVOKED")
        self.edit("DELETE FROM event WHERE run = 'r3' AND number > ?", before["events"])
        self.edit("UPDATE run SET state = ?, reason = NULL, ended = NULL, events = ?, head = ? WHERE run = 'r3'",
                  before["state"], before["events"], before["head"])
        self.accept(store, "r3")

    # Evidence and verification documents

    def test_store_37_every_document(self):
        store = self.open()
        self.until("verified", store)
        contents = {kind: store.read(ANN, "r1", kind) for kind in storage.KINDS}
        self.assertEqual(len(set(contents.values())), 5)
        rows = {kind: digest for kind, _, digest in store.file_rows(ANN, "r1")}
        self.assertEqual(rows, {kind: storage.sha256(content) for kind, content in contents.items()})
        self.assertEqual({row[0]: row[2] for row in self.last(store)["files"]}, rows)
        for kind in storage.KINDS:
            for stranger in (SAME_TENANT, OTHER_TENANT):
                self.refused("PERMISSION_DENIED", store.read, stranger, "r1", kind)
        binding = store.status(ANN, "r1")["binding"]
        for path in self.files():
            content = path.read_bytes()
            for damage in (lambda: path.write_bytes(content + b"x"), path.unlink):
                damage()
                self.refused("EVIDENCE_IDENTITY_MISMATCH", store.accept, ANN, "r1", binding)
                path.write_bytes(content)
        store.accept(ANN, "r1", binding)
        store = self.open()
        self.assertEqual({kind: store.read(ANN, "r1", kind) for kind in storage.KINDS}, contents)
        self.walk(store, 30)
        for kind in storage.KINDS:
            self.refused("expired", store.read, ANN, "r1", kind)
        self.assertEqual((self.files(), len(self.last(store)["files"])), ([], 5))

    def test_store_38_documents_come_together_or_not_at_all(self):
        store = self.open()
        self.until("verifier", store)
        stop_all(store)
        before = store.audit(ANN, "r1")
        for limit in (0, 4096, 8192):
            with full_disk(limit):
                self.refused("AUDIT_UNAVAILABLE", base.steps(store)["verified"])
            self.assertEqual((store.audit(ANN, "r1"), len(self.files())), (before, 2))
        base.steps(store)["verified"]()
        self.assertEqual((len(self.files()), store.audit(ANN, "r1")[1]), (5, True))

    def test_store_38_no_acceptance_with_a_document_missing(self):
        store, rows = self.open(), Store.file_rows
        self.until("verified", store)
        for kind in storage.KINDS:
            def without(who, run):
                return [row for row in rows(store, who, run) if row[0] != kind]
            with self.subTest(kind), mock.patch.object(store, "file_rows", without):
                with mock.patch.object(store, "sound", return_value=True):
                    self.refused("EVIDENCE_IDENTITY_MISMATCH", self.accept, store)

    # Creating the store, and a disk that is really full

    def test_store_39_new_store_is_synced(self):
        place, order, fsync = self.root / "new", [], os.fsync

        def synced(handle):
            order.append((Path(os.readlink(f"/proc/self/fd/{handle}")).name, sorted(os.listdir(place))))
            fsync(handle)

        with mock.patch.object(os, "fsync", synced):
            storage.create(place)
        everything = ["db", "files", "id"]
        self.assertEqual(order, [("new", ["db", "files"]), ("id", everything), ("new", everything),
                                 (self.root.name, everything)])

    def test_store_39_creation_that_was_interrupted(self):
        """The file with the identity comes last. Without it no coordinator starts."""
        real, fsync = self.root / "count", os.fsync
        calls = []
        with mock.patch.object(os, "fsync", lambda handle: (calls.append(1), fsync(handle))):
            storage.create(real)
        for number in range(len(calls)):
            place, left = self.root / f"new {number}", [number]

            def interrupted(handle):
                if not left[0]:
                    raise KeyboardInterrupt
                left[0] -= 1
                fsync(handle)

            with self.subTest(number), mock.patch.object(os, "fsync", interrupted):
                self.assertRaises(KeyboardInterrupt, storage.create, place)
            if (place / "id").exists():
                self.open(place).admit(ANN, "r1", b"x", 1, 1)
            else:
                self.refused("RECOVERY_BLOCKED", self.open, place)
            self.assertRaises(FileExistsError, storage.create, place)

    @unittest.skipUnless(os.geteuid() == 0, "needs root to mount a small file system")
    def test_store_40_no_space_left(self):
        """ENOSPC from a real file system. The older test limits the size of a file instead."""
        small = self.root / "small"
        small.mkdir()
        subprocess.run(["mount", "-t", "tmpfs", "-o", "size=2m,mode=700", "tmpfs", small], check=True)
        try:
            def fill():
                with open(small / "ballast", "ab", buffering=0) as stream, contextlib.suppress(OSError):
                    while stream.write(b"\0" * 4096):
                        pass

            names = list(base.steps(None))
            for number, name in enumerate(names):
                with self.subTest(name):
                    place = small / name
                    storage.create(place)
                    store = self.open(place)
                    if number:
                        self.until(names[number - 1], store)
                    stop_all(store) if name in ("worked", "verified") else None
                    before = store.audit(ANN, "r1") if number else []
                    fill()
                    self.refused("AUDIT_UNAVAILABLE", base.steps(store)[name])
                    self.assertEqual(store.audit(ANN, "r1") if number else store.list(ANN), before)
                    if number:
                        self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "r1", "CANCELLED")
                    self.assertEqual(self.containers.running(), [])
                    (small / "ballast").unlink()
                    store = self.open(place)
                    self.assertTrue(not number or store.audit(ANN, "r1")[1])
                    self.stores.pop().close()
                    shutil.rmtree(place)
        finally:
            for store in self.stores:
                store.close()
            self.stores.clear()
            subprocess.run(["umount", small], check=True)

    def test_store_42_nobody_writes_between_the_check_and_the_write(self):
        """BEGIN IMMEDIATE: a step locks the database before it reads the state that it expects."""
        store, answers = self.open(), []
        self.until("admitted", store)

        def change(row):
            with contextlib.closing(sqlite3.connect(self.place / "db", timeout=0)) as other:
                try:
                    other.execute("UPDATE run SET state = 'cancelled'")
                    answers.append("written")
                except sqlite3.OperationalError as error:
                    answers.append(error.sqlite_errorname)

        store.step(ANN, "r1", "dispatched", ("prepared",), change)
        self.assertEqual(answers, ["SQLITE_BUSY"])

    # STORE-47: found by the code review of the repair

    def test_store_47_clock_jumps_while_a_container_runs(self):
        store = self.open()
        self.until("worker", store)
        self.clock.now += 400 * DAY
        self.refused("CLOCK_UNCONFIRMED", store.read, ANN, "r1", "input")
        self.refused("CLOCK_UNCONFIRMED", store.status, ANN, "r1")
        self.refused("CLOCK_UNCONFIRMED", store.audit, ANN, "r1")
        self.refused("CLOCK_UNCONFIRMED", store.list, ANN)
        self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.assertEqual(self.containers.running(), [])

    def test_store_47_changed_run_that_cannot_be_ended(self):
        store, write = self.open(), Store.write
        self.until("accepted", store)
        self.until("worker", store, "r2")
        self.edit("UPDATE run SET used = 1 WHERE run = 'r1'")
        self.containers.create(store.name(ANN, "gone", "worker"))

        def damaged(statement, values):
            if statement.startswith("INSERT INTO event"):
                error = sqlite3.DatabaseError("database disk image is malformed")
                error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
                raise error
            write(store, statement, values)

        with mock.patch.object(store, "write", damaged):
            self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(self.containers.running(), [store.status(ANN, "r2")["container"]])

    def test_store_47_two_admissions_never_write_at_once(self):
        """Otherwise a crash leaves two files of a run that doesn't exist, and nobody deletes them."""
        store, step, most = self.open(), Store.step, []

        def slow(*arguments, **options):
            time.sleep(0.1)
            most.append(len(self.files()))
            step(store, *arguments, **options)

        def admit():
            with contextlib.suppress(Refused):
                store.admit(ANN, "r1", b"x", 1, 1)

        with mock.patch.object(store, "step", slow):
            threads = [threading.Thread(target=admit) for _ in range(2)]
            [thread.start() for thread in threads]
            [thread.join() for thread in threads]
        self.assertEqual(most, [1, 2])  # The second one finds the file of the admitted run beside its own.

    def test_store_47_time_of_two_threads(self):
        """The time is read and kept in one go. Otherwise a slow thread sets it back, and sound runs look changed."""
        store, entered = self.open(), []

        def clock():
            free = []

            def attempt():
                free.append(store.guard.acquire(blocking=False))
                if free[-1]:
                    store.guard.release()

            other = threading.Thread(target=attempt)
            other.start()
            other.join()
            entered.append(free)
            return self.clock.now

        with mock.patch.object(store, "clock", clock):
            store.now()
        self.assertEqual(entered, [[False]])

    def test_store_47_store_that_lost_its_name(self):
        """The core can't know which containers are its own, so it names them all and stops none."""
        self.until("worker", self.open())
        self.stores.pop().close()
        (self.place / "id").write_bytes(b"")
        with self.assertRaises(Refused) as caught:
            self.open()
        self.assertEqual((caught.exception.code, caught.exception.containers), ("RECOVERY_BLOCKED", self.containers.running()))
        self.assertEqual(len(self.containers.running()), 1)

    def test_store_47_repeated_refusals(self):
        store = self.open()
        self.until("verified", store)
        for _ in range(3):
            self.refused("EVIDENCE_IDENTITY_MISMATCH", store.accept, ANN, "r1", "0" * 64)
            self.refused("EVIDENCE_IDENTITY_MISMATCH", store.accept, ANN._replace(name="amy"), "r1", "0" * 64)
        events = store.audit(ANN, "r1")[0]
        self.assertEqual([event["actor"] for event in events if event["step"] == "refused"], ["ann", "amy"])

    def test_store_47_directory_that_cannot_be_opened_once(self):
        store, opened, failed = self.open(), storage.opened, []
        self.until("accepted", store)

        def fails(name, *arguments, **options):
            if name == storage.folder(ANN, "r1") and not failed:
                failed.append(name)
                raise OSError(24, "Too many open files")
            return opened(name, *arguments, **options)

        with mock.patch.object(storage, "opened", fails):
            store.delete(ANN)
        notes = [event["note"] for event in store.audit(ANN, "r1")[0] if event["step"] == "expired"]
        self.assertEqual((notes, self.files()), ([{"missing": "unknown"}], []))

    # STORE-48: found by an independent review of the repairs of STORE-47

    def stopped_by_the_pass(self, last, code, spoil, restore):
        """The pass stops a container because it can't trust the clock or the database. Then all is well again."""
        self.again()
        store = self.open()
        self.until("verified", store, "r2")  # First, because it stops all containers.
        self.until(last, store)
        self.assertEqual(len(self.containers.running()), 1)
        spoil()
        self.refused(code, store.tidy)
        self.assertEqual(self.containers.running(), [])
        restore()
        return store

    def test_store_48_result_of_a_stopped_container(self):
        def jump(days):
            self.clock.now += days * DAY

        for last, complete in (
            ("worker", lambda store: store.worked(ANN, "r1", b"partial", 5)),
            ("verifier", lambda store: base.steps(store)["verified"]()),
        ):
            for code, spoil, restore in (
                ("CLOCK_UNCONFIRMED", lambda: jump(400), lambda: jump(-400)),
                ("RECOVERY_BLOCKED", lambda: self.edit("UPDATE store SET runs = runs + 1"),
                 lambda: self.edit("UPDATE store SET runs = runs - 1")),
            ):
                for early in (True, False):  # Before the next good pass, or only the pass itself.
                    with self.subTest(last=last, code=code, early=early):
                        store = self.stopped_by_the_pass(last, code, spoil, restore)
                        if early:
                            self.refused("ACCOUNTING_UNKNOWN", complete, store)
                        else:
                            store.tidy()
                        status = store.status(ANN, "r1")
                        self.assertEqual((status["state"], status["reason"], status["container"]),
                                         ("blocked", "ACCOUNTING_UNKNOWN", None))
                        self.assertEqual(status["used"], status["reserved"])
                        store.tidy()
                        self.accept(store, "r2")  # It had no container, so nothing was lost.

    def test_store_48_finished_before_the_pass(self):
        """Its container had already gone when the pass stopped the others, so its result is complete."""
        store = self.open()
        self.until("worker", store)
        stop_all(store)
        self.clock.now += 400 * DAY
        self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.clock.now -= 400 * DAY
        store.worked(ANN, "r1", b"candidate", 5)
        self.assertEqual(store.status(ANN, "r1")["state"], "verifying")

    def test_store_48_documents_of_a_run_that_does_not_exist(self):
        """Nothing is written for it. A crash would leave three files that no pass deletes."""
        store, step, there = self.open(), Store.step, []

        def watched(*arguments, **options):
            there.append(len(self.files()))
            step(store, *arguments, **options)

        with mock.patch.object(store, "step", watched):
            self.refused("PERMISSION_DENIED", store.worked, ANN, "typo", b"c", 1)
            self.refused("PERMISSION_DENIED", store.verified, ANN, "typo", b"o", ["pass"], 1, b"e", b"v")
        self.assertEqual((sum(there), self.files()), (0, []))

    def test_store_48_nothing_is_written_without_a_clock(self):
        store, clocks, there = self.open(), Store.clocks, []
        self.until("worker", store)
        before = len(self.files())
        self.clock.now += 400 * DAY

        def watched():
            there.append(len(self.files()))
            return clocks(store)

        with mock.patch.object(store, "clocks", watched):
            self.refused("CLOCK_UNCONFIRMED", store.admit, ANN, "r2", b"x", 1, 1)
            self.refused("CLOCK_UNCONFIRMED", store.worked, ANN, "r1", b"c", 1)
        self.assertEqual(set(there), {before})

    def test_store_48_store_with_another_name(self):
        """Its own containers don't have this name. So all are named, and "unknown" is no empty list."""
        self.until("worker", self.open())
        self.stores.pop().close()
        found = (self.place / "id").read_bytes()
        for content in ((b"1" if found[:1] == b"0" else b"0") + found[1:], b""):
            with self.subTest(content):
                (self.place / "id").write_bytes(content)
                with self.assertRaises(Refused) as caught:
                    self.open()
                self.assertEqual((caught.exception.code, getattr(caught.exception, "containers", "nothing")),
                                 ("RECOVERY_BLOCKED", self.containers.running()))
                self.assertEqual(len(self.containers.running()), 1)
        with mock.patch.object(self.containers, "running", side_effect=OSError):
            with self.assertRaises(Refused) as caught:
                self.open()
        self.assertIsNone(getattr(caught.exception, "containers", "nothing"))

    # STORE-49: found by the review of the repairs of STORE-48

    def test_store_49_runs_that_cannot_be_read(self):
        store = self.open()
        for number in range(30):
            self.until("worker", store, f"r{number}")
        size = store.query("PRAGMA page_size")[0]["page_size"]
        root = store.query("SELECT rootpage FROM sqlite_master WHERE name = 'run'")[0]["rootpage"]
        with open(self.place / "db", "r+b") as file:
            file.seek((root - 1) * size)
            file.write(b"\xff" * 200)
        store.query("PRAGMA shrink_memory")  # So that it reads the page again.
        self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(self.containers.running(), [])

    def test_store_49_runs_that_cannot_be_read_after_the_periods(self):
        store, everything, asked = self.open(), Store.everything, []
        self.until("worker", store)

        def once():
            asked.append(1)
            if len(asked) > 1:
                raise Refused("RECOVERY_BLOCKED")
            return everything(store)

        with mock.patch.object(store, "everything", once):
            self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(self.containers.running(), [])

    def test_store_49_one_run_that_cannot_be_read(self):
        store, rows = self.open(), Store.rows
        self.until("worker", store)
        self.until("worker", store, "r2")

        def damaged(table, who, run, order="1"):
            if (table, run) == ("event", "r1"):
                raise Refused("RECOVERY_BLOCKED")
            return rows(store, table, who, run, order)

        with mock.patch.object(store, "rows", damaged):
            self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(self.containers.running(), [store.status(ANN, "r2")["container"]])
        store.tidy()
        self.assertEqual([store.status(ANN, run)["reason"] for run in ("r1", "r2")], ["ACCOUNTING_UNKNOWN", None])

    def test_store_49_documents_of_a_run_that_has_ended(self):
        """Its row may be deleted while they are being written. Then nobody would delete them."""
        store, file, asked = self.open(), Store.file, []
        self.until("accepted", store)

        def watched(*arguments):
            asked.append(arguments[2])
            return file(store, *arguments)

        with mock.patch.object(store, "file", watched):
            self.refused("state", store.worked, ANN, "r1", b"c", 1)
            self.refused("state", store.verified, ANN, "r1", b"o", ["pass"], 1, b"e", b"v")
        self.assertEqual(asked, [])

    def test_store_49_stop_of_a_run_that_does_not_exist(self):
        store = self.open()
        self.clock.now += 400 * DAY
        self.refused("CLOCK_UNCONFIRMED", store.stop, ANN, "r1", "CANCELLED")
        self.clock.now -= 400 * DAY
        self.until("worker", store)
        self.assertEqual(store.status(ANN, "r1")["state"], "running")

    def test_store_49_user_stops_a_stopped_container(self):
        store = self.open()
        self.until("worker", store)
        self.clock.now += 400 * DAY
        self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.clock.now -= 400 * DAY
        store.stop(ANN, "r1", "CANCELLED", spent=0)
        status = store.status(ANN, "r1")
        self.assertEqual((status["state"], status["used"]), ("cancelled", status["reserved"]))

    def test_store_49_refused_result_is_recorded(self):
        store = self.open()
        self.until("worker", store)
        self.clock.now += 400 * DAY
        self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.clock.now -= 400 * DAY
        self.refused("ACCOUNTING_UNKNOWN", store.worked, ANN, "r1", b"partial", 5)
        self.assertEqual([event["note"]["code"] for event in store.audit(ANN, "r1")[0] if event["step"] == "refused"],
                         ["ACCOUNTING_UNKNOWN"])

    def test_store_49_pass_without_a_list_of_containers(self):
        """It stops the containers that the database names, and their results don't count."""
        store = self.open()
        self.until("worker", store)
        self.clock.now += 400 * DAY
        with mock.patch.object(self.containers, "running", side_effect=OSError):
            self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.assertEqual(self.containers.running(), [])
        self.clock.now -= 400 * DAY
        self.refused("ACCOUNTING_UNKNOWN", store.worked, ANN, "r1", b"partial", 5)

    def test_store_49_lists_that_differ(self):
        """What is stopped and what counts as stopped come from the same list."""
        store, running, asked = self.open(), self.containers.running, []
        self.until("worker", store)

        def late():
            asked.append(1)
            return [] if len(asked) == 1 else running()

        self.clock.now += 400 * DAY
        with mock.patch.object(self.containers, "running", late):
            self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.assertEqual(set(running()), {store.name(ANN, "r1", "worker")} - store.halted)

    def test_store_49_changed_name_without_a_list_of_containers(self):
        """The row of a changed run may name a container of somebody else."""
        store = self.open()
        self.until("worker", store)
        self.containers.create("postgres")
        self.edit("UPDATE run SET container = 'postgres'")
        self.clock.now += 400 * DAY
        with mock.patch.object(self.containers, "running", side_effect=OSError):
            self.refused("CLOCK_UNCONFIRMED", store.tidy)
        self.assertEqual(self.containers.running(), ["postgres"])

    def test_store_49_container_that_starts_after_a_bad_pass(self):
        store, rows = self.open(), Store.rows
        self.until("admitted", store)

        def damaged(table, *arguments, **options):
            if table == "event":
                raise Refused("RECOVERY_BLOCKED")
            return rows(store, table, *arguments, **options)

        with mock.patch.object(store, "rows", damaged):
            self.refused("RECOVERY_BLOCKED", store.tidy)
        store.dispatch(ANN, "r1")
        stop_all(store)
        store.worked(ANN, "r1", b"complete", 5)
        self.assertEqual(store.status(ANN, "r1")["state"], "verifying")

    def test_store_49_changed_end_is_noted_by_a_late_result(self):
        store = self.open()
        self.until("worker", store)
        self.edit(f"UPDATE run SET ended = {self.clock.now}")
        self.refused("RECOVERY_BLOCKED", store.worked, ANN, "r1", b"c", 1)
        self.edit("UPDATE run SET ended = NULL, state = 'running'")
        self.refused("RECOVERY_BLOCKED", store.worked, ANN, "r1", b"c", 1)
        self.assertEqual((self.containers.running(), len(self.files())), ([], 1))

    def test_store_49_row_that_cannot_be_read_after_the_dispatch(self):
        store, step, row = self.open(), Store.step, Store.row
        self.until("admitted", store)
        failing = []

        def dispatched(*arguments, **options):
            step(store, *arguments, **options)
            if arguments[2] == "dispatched":
                failing.append(1)

        def once(*arguments):
            if failing:
                failing.clear()
                raise Refused("RECOVERY_BLOCKED")
            return row(store, *arguments)

        with mock.patch.object(store, "step", dispatched), mock.patch.object(store, "row", once):
            self.refused("ISOLATION_UNAVAILABLE", store.dispatch, ANN, "r1")
        self.assertEqual(store.status(ANN, "r1")["reason"], "ACCOUNTING_UNKNOWN")

    def test_store_49_ended_run_is_checked_in_one_go(self):
        """Otherwise a pass between the two reads makes a sound run look changed."""
        store, sound, free = self.open(), Store.sound, []
        self.until("accepted", store)

        def watched(*arguments):
            def attempt():
                free.append(store.guard.acquire(blocking=False))
                if free[-1]:
                    store.guard.release()

            other = threading.Thread(target=attempt)
            other.start()
            other.join()
            return sound(store, *arguments)

        with mock.patch.object(store, "sound", watched):
            self.refused("state", store.worked, ANN, "r1", b"c", 1)
        self.assertEqual(set(free), {False})

    # STORE-50: found by the automatic review of the pull request

    def test_store_50_every_refused_clock_stops_the_containers(self):
        for name, call in (("status", lambda store: store.status(ANN, "r1")),
                           ("read", lambda store: store.read(ANN, "r1", "input")),
                           ("list", lambda store: store.list(ANN)),
                           ("admit", lambda store: store.admit(ANN, "r2", b"x", 1, 1))):
            with self.subTest(name):
                self.again()
                store = self.open()
                self.until("worker", store)
                self.clock.now += 3601
                self.refused("CLOCK_UNCONFIRMED", call, store)
                self.assertEqual(self.containers.running(), [])

    def test_store_50_clock_that_fails_stops_the_containers(self):
        store = self.open()
        self.until("worker", store)
        with mock.patch.object(store, "clock", side_effect=OSError):
            self.refused("CLOCK_UNCONFIRMED", store.status, ANN, "r1")
        self.assertEqual(self.containers.running(), [])

    def test_store_50_file_that_appears_during_the_deletion(self):
        """A step that comes too late has created its file after the core has listed the directory."""
        store, names, there = self.open(), storage.names, []
        self.until("verified", store)
        directory, late = storage.folder(ANN, "r1"), "f" * 32

        def listed(handle):
            found = names(handle)
            if not there and set(found) & {name for _, name, _ in store.file_rows(ANN, "r1")}:
                there.append(1)
                if store.row(ANN, "r1")["content"] == "expired":
                    store.writing.add((directory, late))
                    (self.place / "files" / directory / late).write_bytes(b"late")
                else:
                    there.clear()
            return found

        with mock.patch.object(storage, "names", listed):
            receipt = store.delete(ANN)
        self.assertEqual((receipt["r1"]["content"], len(self.files())), ("expired", 1))
        store.writing.clear()
        store.tidy()
        self.assertEqual((store.status(ANN, "r1")["content"], self.files()), ("deleted", []))

    def test_store_50_second_report_after_a_wrong_one(self):
        """Nothing may come between a wrong report and the end of its run."""
        store, stop, second = self.open(), Store.stop, []
        self.until("worker", store)
        stop_all(store)

        def report():
            try:
                store.worked(ANN, "r1", b"second", 5)
                second.append("accepted")
            except Refused as refusal:
                second.append(refusal.code)

        other = threading.Thread(target=report)

        def slow(*arguments, **options):
            other.start()
            other.join(0.3)
            stop(store, *arguments, **options)

        with mock.patch.object(store, "stop", slow):
            self.refused("ACCOUNTING_UNKNOWN", store.worked, ANN, "r1", b"first", -1)
        other.join()
        self.assertEqual((second, store.status(ANN, "r1")["reason"]), (["state"], "ACCOUNTING_UNKNOWN"))

    # STORE-51: found by the last reviews

    def test_store_51_closed_store_stops_nothing(self):
        """Another coordinator may own the containers by now."""
        old = self.open()
        new = self.open()  # Closes the old one.
        self.until("worker", new)
        self.refused("RECOVERY_BLOCKED", old.tidy)
        with contextlib.suppress(Refused):
            old.stop(ANN, "r1", "CANCELLED")
        self.assertEqual(len(self.containers.running()), 1)

    def test_store_51_run_that_cannot_be_read_during_the_sweep(self):
        store, sweep = self.open(), Store.sweep
        self.until("accepted", store)
        self.until("accepted", store, "r2")
        orphans = [self.place / "files" / storage.folder(ANN, run) / ("f" * 32) for run in ("r2", "gone")]
        orphans[1].parent.mkdir()
        for orphan in orphans:
            orphan.write_bytes(b"x")

        def damaged(directory, owners):
            if directory == storage.folder(ANN, "r1"):
                raise Refused("RECOVERY_BLOCKED")
            sweep(store, directory, owners)

        found = storage.names
        with mock.patch.object(store, "sweep", damaged), mock.patch.object(
                storage, "names", lambda handle: sorted(found(handle), key=lambda name: name != storage.folder(ANN, "r1"))):
            self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual([orphan.exists() for orphan in orphans], [False, False])

    def test_store_51_change_found_by_the_audit(self):
        """Reading the audit notes the change too, so putting the row back doesn't help."""
        store = self.open()
        self.until("verified", store)
        approved = store.status(ANN, "r1")["binding"]
        used = store.status(ANN, "r1")["used"]
        self.edit("UPDATE run SET used = 0")
        events, sound = store.audit(ANN, "r1")
        self.assertEqual((events[-1]["previous"], sound), ("broken", False))
        self.edit(f"UPDATE run SET used = {used}, state = 'verifying', reason = NULL, ended = NULL")
        self.refused("RECOVERY_BLOCKED", store.accept, ANN, "r1", approved)

    def test_store_51_change_found_by_the_list(self):
        for change, back in (("ended = 1", "ended = NULL"), ("used = 0", "used = {used}")):
            with self.subTest(change):
                self.again()
                store = self.open()
                self.until("verified", store)
                status = store.status(ANN, "r1")
                self.edit(f"UPDATE run SET {change}")
                self.assertEqual(store.list(ANN), ["r1"])
                back = back.format(used=status["used"])
                self.edit(f"UPDATE run SET state = 'verifying', reason = NULL, ended = NULL, {back}")
                self.refused("RECOVERY_BLOCKED", store.accept, ANN, "r1", status["binding"])

    def test_store_51_wrong_use_and_something_else_wrong(self):
        """Whatever else is wrong with the report, no second one may replace it."""
        def full(*arguments):
            raise Refused("AUDIT_UNAVAILABLE")

        def worked(store, spent):
            store.worked(ANN, "r1", b"candidate", spent)

        def verified(store, spent):
            store.verified(ANN, "r1", b"o", ["pass"] * (store.row(ANN, "r1")["obligations"] + (spent < 0)), spent, b"e", b"v")

        for name, last, report, cleaned, files in (
            ("container still there", "worker", worked, False, None),
            ("container still there", "verifier", verified, False, None),
            ("wrong number of results", "verifier", verified, True, None),
            ("no space for the file", "worker", worked, True, full),
        ):
            with self.subTest(name, last=last):
                self.again()
                stop_all(self)
                store = self.open()
                self.until(last, store)
                if cleaned:
                    stop_all(store)
                with mock.patch.object(store, "file", files) if files else contextlib.nullcontext():
                    self.refused("ACCOUNTING_UNKNOWN", report, store, -1)
                stop_all(store)
                self.refused("state", report, store, 1)
                status = store.status(ANN, "r1")
                self.assertEqual((status["reason"], status["used"]), ("ACCOUNTING_UNKNOWN", status["reserved"]))

    def test_store_51_wrong_use_after_the_result(self):
        """A late report can't end a run that waits for approval."""
        store = self.open()
        self.until("verified", store)
        self.refused("state", store.verified, ANN, "r1", b"o", ["pass"], -1, b"e", b"v")
        self.accept(store)

    def test_store_51_changed_date_does_not_hide_a_run(self):
        """Also if the change can't be noted, or if nobody asked for the list before."""
        store = self.open()
        self.until("verified", store)
        self.edit("UPDATE run SET ended = 1")
        with mock.patch.object(store, "write", side_effect=sqlite3.OperationalError("full")):
            self.assertEqual((store.list(ANN), store.audit(ANN, "r1")[1]), (["r1"], False))
        self.assertFalse(store.audit(ANN, "r1")[1])

    # STORE-52: found by the review before the merge

    def test_store_52_wrong_use_that_cannot_be_written(self):
        """No second report may replace it, although nothing could be noted at that moment."""
        def lock():
            other = sqlite3.connect(self.place / "db", isolation_level=None)
            other.execute("BEGIN IMMEDIATE")
            return other

        def jump():
            self.clock.now += 400 * DAY

        for name, spoil, restore in (
            ("locked", lock, lambda other: other.close()),
            ("number of runs", lambda: self.edit("UPDATE store SET runs = 2"),
             lambda _: self.edit("UPDATE store SET runs = 1")),
            ("clock", jump, lambda _: setattr(self.clock, "now", self.clock.now - 400 * DAY)),
        ):
            for last, call in (("worker", lambda store, spent: store.worked(ANN, "r1", b"c", spent)),
                               ("verifier", lambda store, spent: store.verified(
                                   ANN, "r1", b"o", ["pass"] * store.row(ANN, "r1")["obligations"], spent, b"e", b"v"))):
                with self.subTest(name, last=last):
                    self.again()
                    store = self.open()
                    store.db.execute("PRAGMA busy_timeout = 10")
                    self.until(last, store)
                    stop_all(store)
                    spoiled = spoil()
                    with self.assertRaises(Refused):
                        call(store, None)
                    restore(spoiled)
                    with self.assertRaises(Refused):
                        call(store, 5)

    def test_store_52_wrong_use_of_a_late_report_that_cannot_be_written(self):
        """It says nothing about a run without a container."""
        store = self.open()
        self.until("verified", store)
        with mock.patch.object(store, "write", side_effect=sqlite3.OperationalError("full")):
            with self.assertRaises(Refused):
                store.verified(ANN, "r1", b"o", ["pass"], -1, b"e", b"v")
        self.clock.now += 400 * DAY
        self.refused("CLOCK_UNCONFIRMED", store.verified, ANN, "r1", b"o", ["pass"], -1, b"e", b"v")
        self.clock.now -= 400 * DAY
        self.accept(store)

    def test_store_52_number_that_cannot_grow(self):
        """A damaged number of an event is refused like any other damage, and hides no other run."""
        store = self.open()
        self.until("worker", store)
        self.until("admitted", store, "r2")
        statement = "UPDATE event SET number = 9223372036854775807 WHERE run = 'r1' AND number = 2"
        with contextlib.closing(sqlite3.connect(self.place / "db")) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(statement)
            db.execute("PRAGMA ignore_check_constraints = ON")
            db.execute(statement)
            db.commit()
        self.assertEqual(store.list(ANN), ["r1", "r2"])
        self.assertFalse(store.audit(ANN, "r1")[1])
        self.refused("RECOVERY_BLOCKED", store.status, ANN, "r1")
        self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(self.containers.running(), [])
        self.assertEqual(store.status(ANN, "r2")["state"], "prepared")
        self.refused("RECOVERY_BLOCKED", self.open)

    def test_store_52_closed_store_writes_nothing(self):
        old = self.open()
        self.open()  # Closes the old one.
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(elsewhere)
        with self.assertRaises(Refused):
            old.admit(ANN, "r1", b"x", 1, 1)
        self.assertEqual((os.listdir(elsewhere), self.files()), ([], []))

    def test_store_52_store_that_is_closed_while_it_writes(self):
        store, closed = self.open(), []
        self.until("worker", store)
        stop_all(store)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(elsewhere)
        mkdir = os.mkdir

        def closing(*arguments, **options):
            if not closed:
                closed.append(1)
                mkdir(storage.folder(ANN, "r1"))  # Also a directory of this name must not get the file.
                store.close()
            return mkdir(*arguments, **options)

        with mock.patch.object(os, "mkdir", closing):
            with self.assertRaises(Refused):
                store.worked(ANN, "r1", b"c", 1)
        self.assertEqual((closed, os.listdir(elsewhere / storage.folder(ANN, "r1"))), ([1], []))

    def test_store_52_wrong_use_in_the_wrong_step(self):
        """Also while the database is locked it says nothing about the container that runs."""
        store = self.open()
        store.db.execute("PRAGMA busy_timeout = 10")
        self.until("worker", store)
        with contextlib.closing(sqlite3.connect(self.place / "db", isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")
            with self.assertRaises(Refused):
                store.verified(ANN, "r1", b"o", ["pass"], -1, b"e", b"v")
        self.assertEqual(len(self.containers.running()), 1)
        stop_all(store)
        store.worked(ANN, "r1", b"c", 5)

    def test_store_52_largest_number_of_an_event(self):
        store = self.open()
        self.until("worker", store)
        self.edit("UPDATE event SET number = 1000000000 WHERE number = 2")
        self.refused("RECOVERY_BLOCKED", store.tidy)
        self.assertEqual(self.containers.running(), [])

    def test_store_52_no_handle_left(self):
        store = self.open()
        with mock.patch.object(os, "dup", side_effect=OSError(24, "Too many open files")):
            self.refused("AUDIT_UNAVAILABLE", store.admit, ANN, "r1", b"x", 1, 1)
        self.until("admitted", store)

    # STORE-53: an order to stop that can't be written. The owner asked for this repair on 2027-01-02.

    def crash(self):
        """What a killed process leaves: the locks are gone, and nothing else has happened."""
        store = self.stores.pop()
        store.db.close()
        for handle in (store.files, store.handle):
            os.close(handle)
        store.files = store.handle = None

    @contextlib.contextmanager
    def unwritable(self, why):
        if why == "full disk":
            with full_disk():
                yield
        elif why == "locked":
            self.stores[0].db.execute("PRAGMA busy_timeout = 10")
            with contextlib.closing(sqlite3.connect(self.place / "db", isolation_level=None)) as other:
                other.execute("BEGIN IMMEDIATE")
                yield
        elif why == "unreadable":
            self.stores[0].db.execute("PRAGMA busy_timeout = 10")
            with contextlib.closing(sqlite3.connect(self.place / "db", isolation_level=None)) as other:
                other.execute("BEGIN EXCLUSIVE")
                yield
        else:
            self.clock.now += 2 * 3600
            try:
                yield
            finally:
                self.clock.now -= 2 * 3600

    def ended(self, run="r1", reason="INTERRUPTED", who=ANN):
        store = self.stores[0]
        status = store.status(who, run)
        self.assertEqual((status["state"], status["reason"], status["used"]), ("blocked", reason, 50))
        self.refused("state", store.accept, who, run, status["binding"])

    def test_store_53_order_that_cannot_be_written(self):
        for why in ("full disk", "locked", "unreadable", "clock"):
            for order in ("stop", "delete"):
                for leave in ("close", "crash"):
                    with self.subTest(why=why, order=order, leave=leave):
                        self.again()
                        store = self.open()
                        for run in ("r1", "r2"):
                            self.until("verified", store, run)
                        self.until("verified", store, "other", OTHER_TENANT)
                        approved = {run: store.status(ANN, run)["binding"] for run in ("r1", "r2")}
                        with self.unwritable(why):
                            if order == "delete":
                                with self.assertRaises(Refused):
                                    store.delete(ANN)
                            for run in approved if order == "stop" else ():
                                with self.assertRaises(Refused):
                                    store.stop(ANN, run, "REVOKED")
                        for run in approved:
                            self.refused("AUDIT_UNAVAILABLE", store.accept, ANN, run, approved[run])
                        if leave == "crash":
                            self.crash()
                        self.open()
                        for run in approved:
                            self.ended(run)
                        self.ended("other", who=OTHER_TENANT)  # The core can't know that it wasn't meant.

    def test_store_53_closed_while_nothing_can_be_written(self):
        for why in ("full disk", "locked", "unreadable"):
            with self.subTest(why):
                self.again()
                store = self.open()
                self.until("verified", store)
                with self.unwritable(why):
                    with self.assertRaises(Refused):
                        store.stop(ANN, "r1", "REVOKED")
                    store.close()
                self.open()
                self.ended()

    def test_store_53_process_that_dies(self):
        """A real one: during the order, and after the order has failed."""
        for when in ("during", "after"):
            with self.subTest(when):
                self.again()
                child = os.fork()
                if not child:
                    try:
                        store = self.open()
                        self.until("verified", store)
                        if when == "during":
                            with mock.patch.object(store, "step", lambda *_: os._exit(7)):
                                store.stop(ANN, "r1", "REVOKED")
                        with full_disk(), contextlib.suppress(Refused):
                            store.stop(ANN, "r1", "REVOKED")
                        os._exit(7)
                    finally:
                        os._exit(1)
                self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 7)
                self.open()
                self.ended()

    def test_store_53_closed_in_order(self):
        store = self.open()
        self.until("verified", store)
        self.refused("PERMISSION_DENIED", store.stop, SAME_TENANT, "r1", "CANCELLED")
        self.refused("PERMISSION_DENIED", store.stop, ANN, "unknown", "CANCELLED")
        self.until("verified", store, "stopped")
        store.stop(ANN, "stopped", "CANCELLED")
        self.refused("state", store.stop, ANN, "stopped", "CANCELLED")
        store.delete(SAME_TENANT)
        for _ in range(3):  # It doesn't matter how often.
            store = self.open()
            self.assertEqual(store.status(ANN, "r1")["state"], "verifying")
        self.accept(store)

    def test_store_53_repeated_order(self):
        for order in ("stop", "delete"):
            with self.subTest(order):
                self.again()
                store = self.open()
                self.until("verified", store)
                self.until("verified", store, "other", SAME_TENANT)
                call = (lambda: store.stop(ANN, "r1", "REVOKED")) if order == "stop" else lambda: store.delete(ANN)
                with full_disk():
                    self.refused("AUDIT_UNAVAILABLE", call)
                call()
                store = self.open()
                self.assertEqual(store.status(ANN, "r1")["reason"], "REVOKED" if order == "stop" else "CANCELLED")
                self.accept(store, "other", SAME_TENANT)

    def test_store_53_one_order_of_two(self):
        """That one was written says nothing about the other."""
        store = self.open()
        for run in ("r1", "r2", "r3"):
            self.until("verified", store, run)
        with full_disk():
            for run in ("r1", "r2"):
                self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, run, "REVOKED")
        store.stop(ANN, "r2", "REVOKED")
        self.open()
        self.ended("r1")
        self.ended("r2", "REVOKED")
        self.ended("r3")  # The core can't know that it wasn't meant.

    def test_store_53_order_that_arrives_while_the_store_closes(self):
        """Either the next start knows of it, or the caller hears that nobody has taken it."""
        for order in ("stop", "delete"):
            for when, code in (("before", "AUDIT_UNAVAILABLE"), ("waiting", None), ("too late", "closed")):
                with self.subTest(order=order, when=when):
                    self.again()
                    store, answers = self.open(), []
                    self.until("verified", store)
                    transaction, commit = store.transaction, store.commit

                    def give():
                        try:
                            store.stop(ANN, "r1", "REVOKED") if order == "stop" else store.delete(ANN)
                        except Refused as refusal:
                            answers.append(refusal.code)

                    thread = threading.Thread(target=give)

                    def arrives(now):
                        if when == now:
                            thread.start()
                            limit = time.monotonic() + 10
                            while not (store.doomed or store.deleting) and time.monotonic() < limit:
                                time.sleep(0.001)

                    @contextlib.contextmanager
                    def waits():
                        with transaction():
                            arrives("waiting")
                            yield

                    with mock.patch.object(store, "transaction", waits), store.guard, \
                            mock.patch.object(store, "commit", lambda: (arrives("too late"), commit())):
                        arrives("before")
                        store.close()  # It has the lock, so the order can't be written any more.
                    thread.join(10)
                    self.assertEqual(len(answers), 1)
                    if code == "closed":
                        self.assertEqual(answers, ["closed"])
                        self.assertEqual(self.open().status(ANN, "r1")["state"], "verifying")
                    else:
                        self.open()
                        self.ended()
                    self.refused("closed", store.stop, ANN, "r1", "REVOKED")
                    self.refused("closed", store.delete, ANN)

    def test_store_53_order_that_concerns_no_active_run(self):
        """Nobody else may lose a run that waits for approval because of it."""
        for why in ("full disk", "locked", "unreadable", "clock"):
            with self.subTest(why):
                self.again()
                store = self.open()
                self.until("accepted", store)
                self.until("verified", store, "other", OTHER_TENANT)
                with self.unwritable(why):
                    for call in (lambda: store.stop(ANN, "r1", "REVOKED"), lambda: store.stop(ANN, "unknown", "REVOKED"),
                                 lambda: store.delete(SAME_TENANT)):
                        with contextlib.suppress(Refused):
                            call()
                store = self.open()
                self.accept(store, "other", OTHER_TENANT)
        for name in ("\ud800", 2**70, b"r1", None):
            with self.subTest(name):
                self.again()
                store = self.open()
                self.until("verified", store)
                with contextlib.suppress(Exception):
                    store.stop(SAME_TENANT, name, "REVOKED")
                with contextlib.suppress(Exception):
                    store.delete(SAME_TENANT._replace(project=name))
                self.accept(self.open())

    def test_store_53_changed_run(self):
        """What a changed row says is no proof that the run has ended, or that it doesn't exist."""
        for change, back in (("state = 'accepted', ended = admitted", "state = 'verifying', ended = NULL"),
                             ("ended = admitted", "ended = NULL"),
                             ("state = 'stopping'", "state = 'verifying'"), ("run = 'x'", "run = 'r1'")):
            for order in ("stop", "delete"):
                for why in ("nothing", "full disk"):
                    for restart in (False, True):
                        with self.subTest(change=change, order=order, why=why, restart=restart):
                            self.again()
                            store = self.open()
                            self.until("verified", store)
                            approved = store.status(ANN, "r1")["binding"]
                            self.edit(f"UPDATE run SET {change}")
                            with full_disk() if why == "full disk" else contextlib.nullcontext(), \
                                    contextlib.suppress(Refused):
                                store.stop(ANN, "r1", "REVOKED") if order == "stop" else store.delete(ANN)
                            if restart:
                                store.close()
                            self.edit(f"UPDATE run SET {back}")
                            with self.assertRaises(Refused):
                                if restart:
                                    store = self.open()
                                store.accept(ANN, "r1", approved)

    def test_store_53_two_deletions_at_once(self):
        """The end of one doesn't end the other, whether it succeeds or fails."""
        for fails in (False, True):
            with self.subTest(fails):
                self.again()
                store = self.open()
                self.until("worker", store)
                stop, query, seen = self.containers.stop, store.query, []

                def unreadable(statement, *values):
                    if fails and seen and statement.startswith("SELECT run FROM run WHERE tenant"):
                        raise Refused("RECOVERY_BLOCKED")
                    return query(statement, *values)

                def slow(name):
                    if not seen:  # During the first deletion another one comes and ends.
                        seen.append(1)
                        self.refused("RECOVERY_BLOCKED", store.delete, ANN) if fails else store.delete(ANN)
                        self.refused("AUDIT_UNAVAILABLE", store.admit, ANN, "r2", b"x", 1, 1)
                    return stop(name)

                with mock.patch.object(self.containers, "stop", slow), mock.patch.object(store, "query", unreadable):
                    self.assertEqual(list(store.delete(ANN)), ["r1"])
                self.until("accepted", store, "r2")

    def test_store_53_deletion_that_fails_during_another_one(self):
        """The first one has ended well, the second one can't read the runs."""
        store = self.open()
        self.until("worker", store)
        query, asked = store.query, []

        def unreadable(statement, *values):
            if statement.startswith("SELECT run FROM run WHERE tenant"):
                asked.append(1)
                if len(asked) == 1:
                    store.delete(ANN)
                    raise Refused("RECOVERY_BLOCKED")
            return query(statement, *values)

        with mock.patch.object(store, "query", unreadable):
            self.refused("RECOVERY_BLOCKED", store.delete, ANN)
        self.refused("AUDIT_UNAVAILABLE", store.admit, ANN, "r2", b"x", 1, 1)
        store.delete(ANN)
        self.until("accepted", store, "r2")

    def test_store_53_run_that_vanishes_during_a_deletion(self):
        """The pass deletes its rows after 180 days."""
        store = self.open()
        for run in ("r1", "r2"):
            self.until("accepted", store, run)
        row = store.row

        def vanishes(who, run):
            return None if run == "r1" else row(who, run)

        with mock.patch.object(store, "row", vanishes):
            self.assertEqual(list(store.delete(ANN)), ["r2"])
        self.until("accepted", store, "r3")

    def test_store_53_deletion_while_a_run_of_somebody_else_is_missing(self):
        store = self.open()
        self.until("accepted", store)
        self.until("verified", store, "waiting")
        self.until("accepted", store, "other", OTHER_TENANT)
        self.edit("UPDATE store SET runs = runs + 1")
        self.refused("RECOVERY_BLOCKED", store.delete, ANN)
        self.assertEqual([store.status(ANN, run)["content"] for run in ("r1", "waiting")], ["deleted", "deleted"])

    def test_store_53_order_of_the_core_for_a_changed_run(self):
        store = self.open()
        self.until("verified", store)
        approved = store.status(ANN, "r1")["binding"]
        self.edit("UPDATE run SET state = 'accepted', ended = admitted")
        with full_disk():
            self.refused("AUDIT_UNAVAILABLE", store.tidy)
        self.edit("UPDATE run SET state = 'verifying', ended = NULL")
        self.refused("AUDIT_UNAVAILABLE", store.accept, ANN, "r1", approved)
        self.open()
        self.ended()

    def test_store_53_order_that_arrives_during_the_acceptance(self):
        """The acceptance asks the runtime and reads all files. That takes time."""
        for order in ("stop", "delete"):
            with self.subTest(order):
                self.again()
                store = self.open()
                self.until("verified", store)
                load, threads = store.load, []

                def slow(*arguments):
                    if not threads:
                        threads.append(threading.Thread(target=lambda: (
                            store.stop(ANN, "r1", "CANCELLED") if order == "stop" else store.delete(ANN))))
                        threads[0].start()
                        limit = time.monotonic() + 10
                        while not (store.doomed or store.deleting) and time.monotonic() < limit:
                            time.sleep(0.001)
                    return load(*arguments)

                with mock.patch.object(store, "load", slow):
                    self.refused("AUDIT_UNAVAILABLE", self.accept, store)
                threads[0].join(10)
                self.assertEqual(store.status(ANN, "r1")["state"], "cancelled")

    def test_store_53_order_that_is_carried_out_in_the_end(self):
        """Then nobody else loses a run that waits."""
        store = self.open()
        self.until("verified", store)
        self.until("worker", store, "stopping")
        self.until("verified", store, "other", OTHER_TENANT)
        self.edit("UPDATE run SET state = 'accepted', ended = admitted WHERE run = 'r1'")
        self.refused("state", store.stop, ANN, "r1", "REVOKED")
        with mock.patch.object(store, "end", side_effect=Refused("AUDIT_UNAVAILABLE")):
            self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "stopping", "REVOKED")
        with full_disk():
            self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "stopping", "REVOKED")
        self.accept(self.open(), "other", OTHER_TENANT)

    def test_store_53_deletion_lets_others_work(self):
        """It takes the lock for each run, not for all of them."""
        store, stop, answers = self.open(), self.containers.stop, []
        for run in ("r1", "r2", "r3"):
            self.until("worker", store, run)

        def other():
            store.admit(OTHER_TENANT, "other", b"x", 1, 1)
            answers.append(store.row(ANN, "r3")["ended"])

        thread = threading.Thread(target=other)

        def slow(name):
            if name == store.name(ANN, "r1", "worker") and not thread.ident:
                thread.start()
            time.sleep(0.05)
            return stop(name)

        with mock.patch.object(self.containers, "stop", slow):
            store.delete(ANN)
        thread.join(10)
        self.assertEqual(answers, [None])

    def test_store_53_deletion_goes_on_after_an_error(self):
        store, step = self.open(), Store.step
        for run in ("r1", "r2"):
            self.until("accepted", store, run)

        def fails(who, run, *arguments, **options):
            if run == "r1":
                raise Refused("AUDIT_UNAVAILABLE")
            step(store, who, run, *arguments, **options)

        with mock.patch.object(store, "step", fails):
            self.refused("AUDIT_UNAVAILABLE", store.delete, ANN)
        self.assertEqual([store.status(ANN, run)["content"] for run in ("r1", "r2")], ["kept", "deleted"])

    def test_store_53_run_that_is_admitted_while_its_order_waits(self):
        store = self.open()
        both, admitted = store.both, []

        def noticed(*arguments):
            if not admitted:
                admitted.append(1)
                self.until("admitted", store)
            return both(*arguments)

        with mock.patch.object(store, "both", noticed), \
                mock.patch.object(store, "write_step", self.only_admissions(store.write_step)):
            self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "r1", "REVOKED")
        self.refused("AUDIT_UNAVAILABLE", store.dispatch, ANN, "r1")

    def only_admissions(self, write_step):
        def fails(who, run, name, *arguments):
            if name != "admitted":
                raise Refused("AUDIT_UNAVAILABLE")
            write_step(who, run, name, *arguments)
        return fails

    def test_store_53_pass_tries_again(self):
        """Nobody can repeat the orders of the core itself, and nobody else should pay for them."""
        store = self.open()
        self.until("verified", store)
        self.until("worker", store, "wrong use")
        self.until("verified", store, "other", OTHER_TENANT)
        with full_disk():
            self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "r1", "REVOKED")
            with self.assertRaises(Refused):
                store.worked(ANN, "wrong use", b"c", -1)
        store.tidy()
        found = [store.status(ANN, run) for run in ("r1", "wrong use")]
        self.assertEqual([(status["reason"], status["used"]) for status in found],
                         [("REVOKED", 50), ("ACCOUNTING_UNKNOWN", 100)])
        self.accept(self.open(), "other", OTHER_TENANT)

    def test_store_53_pass_charges_what_was_reported(self):
        for last, spent, used in (("worker", 7, 7), ("verified", 7, 57), ("verified", -1, 100), ("worker", None, 100)):
            with self.subTest(last=last, spent=spent):
                self.again()
                store = self.open()
                self.until(last, store)
                with full_disk():
                    self.refused("AUDIT_UNAVAILABLE", store.stop, ANN, "r1", "CANCELLED", spent)
                store.tidy()
                status = store.status(ANN, "r1")
                self.assertEqual((status["state"], status["used"]), ("cancelled", used))

    def test_store_53_order_without_a_run(self):
        store = self.open()
        with contextlib.suppress(Refused):
            store.stop(ANN, None, "CANCELLED")
        self.until("accepted", store)

    def test_store_53_deletion_that_fails_while_the_store_closes(self):
        """It enters one list before it leaves the other, so they have to be read the other way round."""
        store, project = self.open(), ANN[:2]
        self.until("verified", store)

        class Doomed(dict):
            def __bool__(doomed):
                before = len(doomed) > 0
                doomed[project] = "CANCELLED", None
                store.deleting.clear()
                return before

        store.doomed, store.deleting = Doomed(), [project]
        self.open()
        self.ended()

    def rename(self, old, new):
        with contextlib.closing(sqlite3.connect(self.place / "db")) as db, db:
            for table in ("run", "event", "file"):
                db.execute(f"UPDATE {table} SET run = ? WHERE run = ?", (new, old))

    def test_store_53_run_that_was_renamed(self):
        """The number of runs fits, but the order names a run that isn't there."""
        for when in ("close", "admission"):
            with self.subTest(when):
                self.again()
                store = self.open()
                self.until("verified", store)
                approved = store.status(ANN, "r1")["binding"]
                self.rename("r1", "x")
                self.refused("PERMISSION_DENIED", store.stop, ANN, "r1", "REVOKED")
                if when == "close":
                    store.close()
                else:
                    with mock.patch.object(store, "commit", side_effect=sqlite3.OperationalError("disk I/O error")):
                        self.refused("AUDIT_UNAVAILABLE", store.admit, ANN, "r1", b"x", 1, 1)
                self.rename("x", "r1")
                if when == "close":
                    store = self.open()
                with self.assertRaises(Refused):
                    store.accept(ANN, "r1", approved)

    def test_store_53_run_that_was_taken_away(self):
        """While the store closes its row is missing. Then it comes back."""
        store = self.open()
        self.until("verified", store)
        approved = store.status(ANN, "r1")["binding"]
        with contextlib.closing(sqlite3.connect(self.place / "db")) as db, db:
            row = db.execute("SELECT * FROM run").fetchone()
            db.execute("DELETE FROM run")  # Without "foreign_keys" its files and events stay.
        self.refused("PERMISSION_DENIED", store.stop, ANN, "r1", "REVOKED")
        store.close()
        self.edit(f"INSERT INTO run VALUES ({', '.join('?' * len(row))})", *row)
        self.refused("state", self.open().accept, ANN, "r1", approved)

    def test_store_53_mark_with_an_unclear_commit(self):
        """It is on the disk although the commit reports an error. That is no crash."""
        self.until("verified", self.open())
        self.stores.pop().close()
        mark_open, commit = Store.mark_open, Store.commit

        def unclear(store):
            commit(store)
            raise sqlite3.OperationalError("disk I/O error")

        def marking(store, still):
            with mock.patch.object(Store, "commit", unclear):
                mark_open(store, still)

        with mock.patch.object(Store, "mark_open", marking):
            store = self.open()
            self.assertEqual(store.status(ANN, "r1")["state"], "verifying")
            store.close()
        self.accept(self.open())

    def test_store_53_deletion_that_cannot_read_the_runs(self):
        store = self.open()
        self.until("verified", store)
        self.until("verified", store, "other", SAME_TENANT)
        with self.unwritable("unreadable"), self.assertRaises(Refused):
            store.delete(ANN)
        self.refused("AUDIT_UNAVAILABLE", store.admit, ANN, "r2", b"x", 1, 1)
        self.accept(store, "other", SAME_TENANT)
        self.assertEqual(list(store.delete(ANN)), ["r1"])
        self.until("accepted", store, "r2")

    def test_store_53_start_without_the_mark(self):
        """If the mark can't be written, no order may be taken."""
        commit, number = Store.commit, 0
        self.until("verified", self.open())
        self.stores.pop().close()
        while True:
            number += 1
            calls = []

            def fails(store):
                calls.append(1)
                if len(calls) == number:
                    raise sqlite3.OperationalError("disk I/O error")
                commit(store)

            try:
                with mock.patch.object(Store, "commit", fails):
                    self.open()
                break
            except Refused as refusal:
                self.assertEqual(refusal.code, "AUDIT_UNAVAILABLE")
        self.assertGreater(number, 2)  # The pass and the mark.
        self.assertEqual(self.stores[0].status(ANN, "r1")["state"], "verifying")
        self.crash()
        self.open()
        self.ended()

    def test_store_53_start_after_a_crash_fails(self):
        """The mark stays until every run has ended."""
        self.until("verified", self.open())
        self.crash()
        with full_disk():
            self.refused("AUDIT_UNAVAILABLE", self.open)
        self.clock.now += 30 * DAY
        self.refused("CLOCK_UNCONFIRMED", self.open)
        self.clock.now -= 30 * DAY
        with mock.patch.object(self.containers, "running", side_effect=OSError("no answer")):
            self.refused("CLEANUP_UNCONFIRMED", self.open)
        self.open()
        self.ended()

    def test_store_53_start_after_a_crash_fails_once(self):
        """Whatever it has done until then, the next start still knows of the crash."""
        commit, number, calls = Store.commit, 0, [0]

        def fails(store):
            calls[0] += 1
            if calls[0] == number:
                raise sqlite3.OperationalError("disk I/O error")
            commit(store)

        while calls[0] >= number:
            self.again()
            for run in ("r1", "r2", "r3"):
                self.until("verified", self.stores[0] if self.stores else self.open(), run)
            self.crash()
            number, calls[0] = number + 1, 0
            with mock.patch.object(Store, "commit", fails), contextlib.suppress(Refused):
                self.open()
            self.open()
            for run in ("r1", "r2", "r3"):
                self.ended(run)
        self.assertGreater(number, 5)  # Three runs, the pass and the mark.

    def test_store_53_mark_that_cannot_be_removed(self):
        """Then it counts as a crash, and the store is closed all the same."""
        store = self.open()
        self.until("verified", store)
        with full_disk():
            store.close()
        self.assertIsNone(store.handle)
        self.open()
        self.ended()


if __name__ == "__main__":
    unittest.main()
