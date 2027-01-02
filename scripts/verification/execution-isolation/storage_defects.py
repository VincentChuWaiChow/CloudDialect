#!/usr/bin/env python3
"""Do the tests of the storage prototype notice a mistake? Plants one defect at a time in a copy.

Usage: storage_defects.py [RESULT_FILE]. Exits with 1 if a defect isn't found or a planted text isn't there.
First all tests except the slow one that kills the process; only what they miss meets that one too.
"""

import concurrent.futures
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
FILES = ("storage_prototype.py", "test_storage_prototype.py", "test_storage_repairs.py")
KILL = "test_store_02_03_12_killed_at_every_system_call"
SOURCE = (HERE / FILES[0]).read_text()

# What is wrong, the text in the prototype, and what replaces it. The first three were missed on 2026-12-31.
DEFECTS = (
    ("transaction doesn't lock at its beginning", '"BEGIN IMMEDIATE"', '"BEGIN"'),
    ("new store isn't synced", "COMMIT\")\n    sync(place)\n", "COMMIT\")\n"),
    ("budget used up exactly can't be accepted", 'if row["used"] > row["reserved"]:', 'if row["used"] >= row["reserved"]:'),
    ("directory above a new store isn't synced", "    sync(place.parent)\n", ""),
    ("lock file isn't synced", '.st_ino}".encode())\n        os.fsync(handle)', '.st_ino}".encode())'),
    # Retention
    ("only a run with results ends after 30 days", 'if self.actual < self.approval_until(row):', 'if self.actual < self.approval_until(row) or not row["results"]:'),
    ("run ends one second late", 'if self.actual < self.approval_until(row):', 'if self.actual <= self.approval_until(row):'),
    ("steps go on after the deadline", "and now >= self.approval_until(row):", "and False:"),
    ("late end makes content last longer", 'min(row["ended"], self.approval_until(row)) if sound else row["ended"]', 'row["ended"]'),
    ("content deleted one second late", 'row["content"] == "kept" and self.actual >= until', 'row["content"] == "kept" and self.actual > until'),
    ("content readable at the deadline", "self.now() >= self.content_until(row):", "self.now() > self.content_until(row):"),
    ("audit deleted one second late", 'and self.actual >= row["ended"] + AUDIT_DAYS', 'and self.actual > row["ended"] + AUDIT_DAYS'),
    ("audit deleted before the content", 'if self.row(who, run)["content"] == "deleted" and self.actual', 'if self.actual'),
    ("deletion claimed although files are left", '["content"] == "expired" and cleared:', '["content"] == "expired":'),
    ("interrupted deletion isn't finished", 'if row["content"] == "expired" or row["content"] == "kept"', 'if row["content"] == "kept"'),
    ("one run that fails stops the pass", '                except Refused as refusal:  # The other runs still get their turn.\n                    problem = problem or refusal', '                except Refused as refusal:  # The other runs still get their turn.\n                    raise'),
    # Clock
    ("clock may jump ahead", 'if not -error <= now - self.seen <= off:', 'if not -error <= now - self.seen:'),
    ("clock may jump back", 'if not -error <= now - self.seen <= off:', 'if not now - self.seen <= off:'),
    ("limit of the clock is exclusive", 'if not -error <= now - self.seen <= off:', 'if not -error < now - self.seen < off:'),
    ("time goes back", 'self.actual, self.seen = now, max(self.seen, now)', 'self.actual, self.seen = now, now'),
    ("time isn't remembered over a start", '"UPDATE store SET runs = runs + ?, seen = max(seen, ?)", (int(name == "admitted"), now)', '"UPDATE store SET runs = runs + ?", (int(name == "admitted"),)'),
    # Audit
    ("changed dates are believed", 'if row is None or self.sound(who, run, row) or', 'if True or'),
    ("second change after the first was found", 'now.items() <= body.items()\n                and (last', 'True\n                and (last'),
    ("found change begins its periods again each day", 'or row["ended"] is not None and self.marked(who, run, row):', 'or False:'),
    ("changed content state is believed", 'row.update(reason="RECOVERY_BLOCKED", content="kept")', 'row.update(reason="RECOVERY_BLOCKED")'),
    ("broken chain is continued", '"broken" if broken else row["head"]', 'row["head"]'),
    ("rows aren't compared with the chain", 'row["head"]) and now.items() <= body.items()', 'row["head"])'),
    ("hashes of the chain aren't compared", "(number, number, previous):", '(number, number, body.get("previous")):'),
    ("refusals aren't recorded", "if refusal.code in DENIALS:", "if False:"),
    ("refusal without its reason", '({"note": note} if note else {})', '{}'),
    ("missing run isn't noticed", 'if found["noted"] != found["found"] or', 'if found["noted"] < found["found"] or'),
    ("added run isn't noticed", 'if found["noted"] != found["found"] or', 'if found["noted"] > found["found"] or'),
    ("deleted run is still counted", '                self.write("UPDATE store SET runs = runs - 1", ())\n', ""),
    # Boundaries
    ("links are followed", "os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW", "os.O_RDONLY | os.O_DIRECTORY"),
    ("unexpected file is deleted", 'if not re.fullmatch("[0-9a-f]{32}", name) or not is_file(name, inside):', "if not is_file(name, inside):"),
    ("unexpected directory is swept", 'if not re.fullmatch("[0-9a-f]{64}", directory):', "if False:"),
    ("link with the name of a file is deleted", 'name) or not is_file(name, inside):', "name):"),
    ("link instead of a file is read", '                    with opened(name, FILE, inside) as handle:', '                    with opened(name, os.O_RDONLY | os.O_NONBLOCK, inside) as handle:'),
    ("containers of other stores are stopped", 'if name.startswith(f"clouddialect-{self.id}-") and name not in used:', 'if name not in used:'),
    ("two stores use the same container names", 'f"clouddialect-{self.id}-{folder', 'f"clouddialect-{folder'),
    ("others may open the store", 'or found.st_mode & 0o077:', ':'),
    ("database may be a link", 'if not is_file(file, handle) or os.stat(file, dir_fd=handle).st_nlink != 1:', 'if os.stat(file, dir_fd=handle).st_nlink != 1:'),
    ("pass deletes a file that is being written", 'elif name not in keep and (directory, name) not in self.writing:', 'elif name not in keep:'),
    # Cleanup
    ("end of a container isn't checked", "        self.confirm_cleanup(who, run)\n        row.update(container=None", "        row.update(container=None"),
    ("acceptance doesn't check the containers", '            self.confirm_cleanup(who, run)\n            if row["used"]', '            if row["used"]'),
    ("no answer counts as a cleanup", '        except Refused:\n            return False', '        except Refused:\n            return True'),
    ("word of the runtime counts as a cleanup", '            clean = self.gone(who, run)\n', '            clean = True\n'),
    ("only the worker is stopped", 'for role in ("worker", "verifier")}', 'for role in ("worker",)}'),
    ("start without an answer about containers", '            left = self.left_over()\n', '            try:\n                left = self.left_over()\n            except Refused:\n                left = set()\n'),
    ("order to stop is forgotten without storage", "                problem = refusal  # Whatever", "                problem = refusal\n                self.doomed.pop(key, None)  # Whatever"),
    ("order is forgotten because of what a row says", "                problem = refusal  # Whatever", "                problem = refusal\n                if refusal.code in ('state', 'PERMISSION_DENIED'):\n                    self.doomed.pop(key, None)\n                # Whatever"),
    ("container that couldn't be created goes on", '                self.stop(who, run, "ACCOUNTING_UNKNOWN")\n                raise Refused("ISOLATION', '                raise Refused("ISOLATION'),
    # Budget
    ("dispatch when the budget is used up exactly", 'if row["used"] >= row["reserved"]:', 'if row["used"] > row["reserved"]:'),
    ("dispatch doesn't check the budget", 'if row["used"] >= row["reserved"]:', "if False:"),
    ("acceptance doesn't check the budget", 'if row["used"] > row["reserved"]:', "if False:"),
    ("negative use", "type(value) is int and 0 <= value", "type(value) is int and -(2**53) < value"),
    ("use that is no integer", "type(value) is int and", "value is not None and"),
    ("sum may shrink", 'if not broken and row["used"] < used:', "if False:"),
    ("unknown use lowers the sum", '                row["used"] = max(row["used"], row["reserved"])', '                row["used"] = row["reserved"]'),
    ("unknown use isn't charged", 'if not clean or not known and (row["container"] or spent is not None):', 'if not clean:'),
    ("reservation of nothing", "if not amount(reserved) or not reserved:", "if not amount(reserved):"),
    # From the five reviews of 2026-12-31
    ('content deleted because the stored time says so', 'or row["content"] == "kept" and self.actual >= until', 'or row["content"] == "kept" and self.seen >= until'),
    ("clock of a running core isn't compared", 'if abs((now - self.started[0]) - (passed - self.started[1])) > self.limits[0]:', 'if False:'),
    ('dates in the future are believed', 'if max(row["admitted"], row["ended"] or 0) > self.seen:', 'if False:'),
    ('found change with a date in the future', '(row["ended"] or 0) <= self.seen and body', 'body'),
    ('time confirmed while a coordinator runs', 'fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)', 'pass'),
    ('note of a change without its number and hash', '(last["number"], sha256(last["body"].encode())) == (row["events"], row["head"]))', 'True)'),
    ("change isn't noted when it is found", '                if refusal.code == "RECOVERY_BLOCKED" and name not in ENDING:', '                if False:'),
    ("change isn't noted when it is read", '            with contextlib.suppress(Refused):\n                self.find_change(who, run)\n            raise', '            raise'),
    ('dates hide a changed run', '* DAY or (\n            not self.sound(who, row["run"], row) and not self.marked(who, row["run"], row))', '* DAY or (\n            False)'),
    ('changed run lowers its charge', 'row["used"] = max(known[1] + [row["reserved"]])', 'row["used"] = row["reserved"]'),
    ('changed reservation is believed', 'row["reserved"] = max(known[0], default=0)', 'pass'),
    ('trigger in the database', 'if db.execute(tables).fetchall() != ours.execute(tables).fetchall():', 'if False:'),
    ("rows without their run aren't noticed", ' or self.query("PRAGMA foreign_key_check"):', ':'),
    ("event that can't be read stops everything", 'except (ValueError, RecursionError):', 'except ValueError:'),
    ("late refusals aren't recorded", '"CLEANUP_UNCONFIRMED", "expired")', '"CLEANUP_UNCONFIRMED")'),
    ("wrong amounts aren't recorded", '"ACCOUNTING_UNKNOWN", "CLEANUP_UNCONFIRMED", "expired")', '"CLEANUP_UNCONFIRMED", "expired")'),
    ('copy of a store starts', ' or int(found[2]) != os.fstat(handle).st_ino:', ':'),
    ('database of another store', 'if db.execute("SELECT id FROM store").fetchall() != [(name,)]:', 'if False:'),
    ('database with two names', ' or os.stat(file, dir_fd=handle).st_nlink != 1:', ':'),
    ('journal that is no file', 'for file in {"db", "db-journal", "db-wal", "db-shm"} & set(names(handle)) | {"db"}:', 'for file in ("db",):'),
    ('store of another user', 'found.st_uid != os.geteuid() or ', ''),
    ('others may read the directory of a run', 'os.mkdir(directory, 0o700, dir_fd=files)', 'os.mkdir(directory, 0o777, dir_fd=files)'),
    ('others may read a file', 'os.open(name, flags, 0o600, dir_fd=inside)', 'os.open(name, flags, 0o666, dir_fd=inside)'),
    ('FIFO instead of a file is read', 'if stat.S_ISREG(os.fstat(handle).st_mode):', 'if True:'),
    ('files of a changed run are swept', 'if row and self.sound(who, run, row):', 'if row:'),
    ('content without a run is deleted', 'if len(found) > 1:', 'if False:'),
    ("missing files aren't named", 'note={"missing": missing} if missing else None', 'note=None'),
    ('old notes about entries stay', '            self.unexpected.clear()\n', ''),
    ('answer that is no list', 'type(found) is not list or ', 'found is None or '),
    ('names of another form', 're.fullmatch("[^/]+", name)', 'True'),
    ('stop waits for other work', '        for name in self.both(who, run):  # At once, whatever else is going on.\n            self.halt(name)\n', ''),
    ('container that starts during a stop', '            for name in self.both(who, run):  # Again, because one may have started in between.\n                self.halt(name)\n', ''),
    ('deletion of a project ends at the first error', 'except Refused as refusal:  # The other runs are still stopped and deleted.\n                problem = problem or refusal\n                continue', 'except Refused:  # The other runs are still stopped and deleted.\n                raise'),
    ("pass doesn't stop left-over containers", '                self.left_over({row["container"] for _, _, row in runs if row["ended"] is None})', '                pass'),
    ("uncertain cleanup isn't charged", 'if not clean or not known and', 'if not amount(spent) and'),
    ('wrong report can be replaced', 'if refusal.code == "ACCOUNTING_UNKNOWN":', 'if False:'),
    # From the code review of the repair
    ("containers go on when the clock jumps", '                self.halt_all()\n                raise\n            self.actual', '                raise\n            self.actual'),
    ("containers go on when a run is missing", '                self.count()\n                runs = self.everything()\n', '                runs = self.everything()\n'),
    ("containers go on when the runs can't be read", '                runs = self.everything()\n            except Refused:\n                self.halt_all()\n                raise\n            self.unexpected', '            except Refused:\n                self.halt_all()\n                raise\n            runs = self.everything()\n            self.unexpected'),
    ("containers go on when the runs can't be read any more", '            try:\n                runs = self.everything()\n            except Refused:\n                self.halt_all()\n                raise\n', '            runs = self.everything()\n'),
    ("container of a run that can't be read goes on", '                    self.halt_active(self.both(who, run))  # Nobody', '                    pass  # Nobody'),
    ("result of a container that the pass stopped counts", '        self.halted |= found\n', ''),
    ("nothing is stopped without a list", '                found = set().union(', '                set().union('),
    ("refused result of such a run isn't recorded", ' and not ending and name != "refused"', ' and not ending'),
    ("use of a stopped container is believed", 'known = amount(spent) and row["container"] not in self.halted', 'known = amount(spent)'),
    ("documents of an ended run are written", '                if row["ended"] is not None:\n                    sound', '                if False:\n                    sound'),
    ("change isn't noted by a late result", '                    self.find_change(who, run)\n                    raise Refused("state" if', '                    raise Refused("state" if'),
    ("ended run is checked without the lock", '            with self.guard:\n                row = self.row(who, run)\n                if row is None', '            with contextlib.nullcontext():\n                row = self.row(who, run)\n                if row is None'),
    ("changed row names the container to stop", 'set().union(*(self.both(who, run) for who, run, _ in self.everything()))', '{row["container"] for _, _, row in self.everything() if row["container"]}'),
    ("new container counts as stopped", '                self.halted.discard(container)  # This one is new.\n', ''),
    ("row isn't read after the dispatch as part of it", '            try:\n                container = self.row(who, run)["container"]\n', '            container = self.row(who, run)["container"]\n            try:\n'),
    ("list doesn't note a change", '                self.find_change(who, run)\n        return [run for', '                pass\n        return [run for'),
    ("wrong use isn't looked at first", '        self.check_use(who, run, spent, "worked", ("running",))\n', ''),
    ("wrong use is forgotten if it can't be written", '                    if due:\n', '                    if False:\n'),
    ("late report dooms a run without a container", 'due = row and row["container"] and row["state"] in expects', 'pass'),
    ("wrong use in the wrong step ends the run", ' and row["state"] in expects\n                    if due', '\n                    if due'),
    ("number that the tables don't allow isn't damage", ', sqlite3.SQLITE_CONSTRAINT)', ')'),
    ("number of an event can be any", ' CHECK (number BETWEEN 1 AND 1000000000)', ''),
    ("too large a number isn't refused", '(sqlite3.Error, OverflowError)', 'sqlite3.Error'),
    ("closed store writes", 'if self.files is None:  # Closed', 'if False:  # Closed'),
    ("wrong use of a late report ends a finished run", '"ACCOUNTING_UNKNOWN" if row["container"] else "state"', '"ACCOUNTING_UNKNOWN"'),
    ("audit doesn't note a change", '                self.find_change(who, run)\n            return [parse', '                pass\n            return [parse'),
    ("closed store stops containers", 'if self.handle is None:  # Without', 'if False:  # Without'),
    ("run that can't be read ends the sweep", '                except Refused as refusal:  # The other directories still get their turn.\n                    problem = problem or refusal\n', ''),
    ("what is left counts as deleted", 'return self.remove_empty(directory)  # Whatever', 'self.remove_empty(directory)\n        return True  # Whatever'),
    ("second report comes before the end of a wrong one", '        with self.guard:\n            try:\n                self.step(who, run, name, expects, refuse)', '        with contextlib.nullcontext():\n            try:\n                self.step(who, run, name, expects, refuse)'),
    ("order to stop a run that didn't exist blocks it", 'self.ordered(who, None if name == "admitted" else run)', 'self.ordered(who, run)'),
    ("admitted run stays one to stop", '        if name == "admitted":  # Only now', '        if False:  # Only now'),
    ("order is forgotten although the admission fails", '                # An order to stop a run that didn\'t exist means', '                self.doomed.pop(key, None) if name == "admitted" else None\n                # An order to stop a run that didn\'t exist means'),
    # Orders to stop that can't be written
    ("waiting run goes on after a crash", 'if crashed or not waiting', 'if not waiting'),
    ("store isn't marked as open", '        self.mark_open(lambda: True)', '        self.mark_open(lambda: False)'),
    ("store is marked before the runs have ended", '        crashed = self.query(', '        self.ready = True\n        crashed = self.query('),
    ("order that couldn't be written is forgotten by closing", 'self.mark_open(self.order_left)', 'self.mark_open(lambda: False)'),
    ("closing in order counts as a crash", 'self.mark_open(self.order_left)', 'self.mark_open(lambda: True)'),
    ("closing asks for orders before it has the lock", '        with self.transaction():  # Ask only now: getting the lock can take a while, and an order may arrive.\n            self.write("UPDATE store SET open = ?", (int(still()),))', '        still = int(still())\n        with self.transaction():\n            self.write("UPDATE store SET open = ?", (still,))'),
    ("store stays locked if the mark can't be removed", '            except Refused:  # The mark stays, so the next start takes it for a crash.\n                pass\n            finally:\n', '            except Refused:\n                return\n            else:\n'),
    ("order that waits isn't known to who closes", '        self.doomed[key] = reason, spent  # Before all', '        pass  # Before all'),
    ("order that waits is forgotten with another one", '            self.doomed[key] = reason, spent  # Again', '            pass  # Again'),
    ("any order counts when the store closes", 'self.mark_open(self.order_left)', 'self.mark_open(lambda: bool(self.doomed))'),
    ("run that is missing counts as no order when the store closes", '        self.count()  # A run that is missing may come back.\n        for', '        for'),
    ("changed row counts as the end of the run", 'return row["ended"] is not None and (self.sound(who, run, row) or self.marked(who, run, row))', 'return row["ended"] is not None'),
    ("order that comes too late isn't told apart", '            self.halt(name)\n        if self.closing:', '            self.halt(name)\n        if False:'),
    ("deletion that comes too late isn't told apart", '        try:\n            if self.closing:', '        try:\n            if False:'),
    ("store says too late that it closes", '            self.closing = True  # First', '            pass  # First'),
    ("crash ends only the first waiting run", 'if crashed or not waiting', 'if (crashed and not (crashed := 0)) or not waiting'),
    ("written order is remembered", 'reason=reason))\n                self.doomed.pop(key, None)', 'reason=reason))'),
    ("deletion that waits isn't known to who closes", 'return project in self.deleting or project', 'return project'),
    ("deletion that waits is forgotten with another one", '            self.deleting.remove(who[:2])', '            self.deleting[:] = [project for project in self.deleting if project != who[:2]]'),
    ("deletion that fails is forgotten", '        except BaseException:\n            self.doomed[who[:2]] = "CANCELLED", None\n', '        except BaseException:\n'),
    ("run that vanishes ends the deletion", 'ended = row is None or self.has_ended', 'ended = self.has_ended'),
    ("deletion stops only one run", '                        self.stop(who, run, "CANCELLED")\n            self.doomed', '                        self.stop(who, run, "CANCELLED")\n                    break\n            self.doomed'),
    ("deletion holds the lock all the time", '            for run in runs:  # Without the lock, because stopping takes time and others want to work.\n                ended = False\n                with contextlib.suppress(Refused):\n                    row = self.row(who, run)\n                    ended = row is None or self.has_ended(who, run, row)\n                if not ended:\n                    with contextlib.suppress(Refused):  # Below it is tried again.\n                        self.stop(who, run, "CANCELLED")\n', '            with self.guard:\n                for run in runs:\n                    with contextlib.suppress(Refused):\n                        self.stop(who, run, "CANCELLED")\n'),
    ("order that arrives during a step is ignored", '        ending = name in ENDING\n        try:\n', '        ending = name in ENDING or not self.ordered(who, run) and name != "admitted"\n        try:\n'),
    ("order of the core for a changed run is forgotten", '                self.doomed[who.tenant, who.project, run] = "RECOVERY_BLOCKED", None\n                for', '                for'),
    ("order for a changed run never ends", '                if refusal.code == "state":\n', '                if False:\n'),
    ("run that is stopping counts as one to stop", 'sound and (row["state"] == "stopping" or not self.ordered(who, run))', 'sound and not self.ordered(who, run)'),
    ("order for a renamed run is forgotten by closing", '                    sound and (row["state"] == "stopping" or not self.ordered(who, run))', '                    row["state"] == "stopping" or not self.ordered(who, run)'),
    ("pass doesn't try an order again", 'if order := self.doomed.get((who.tenant, who.project, run)):', 'if order := None:'),
    ("pass forgets why a run is to be stopped", '                self.stop(who, run, *order)', '                self.stop(who, run, "CANCELLED", order[1])'),
    ("pass forgets what a run has used", 'self.stop(who, run, *order)', 'self.stop(who, run, order[0])'),
    ("closing reads the orders in the wrong order", 'if not self.deleting and not self.doomed:', 'if not self.doomed and not self.deleting:'),
    ("mark with an unclear commit is a crash", '            if not self.query("SELECT open FROM store")[0]["open"]:\n                raise', '            raise'),
    ("start goes on without the mark", '            if not self.query("SELECT open FROM store")[0]["open"]:\n                raise', '            pass'),
    ("changed row counts as stopping", '            if not self.has_ended(who, run, row) and not (', '            if not self.has_ended(who, run, row) and row["state"] != "stopping" and not ('),
    ("deletion doesn't notice that a run is missing", '                problem = refusal\n                self.doomed[who[:2]] = "CANCELLED", None', '                problem = refusal'),
    ("missing run of somebody else keeps the content", '                problem = refusal\n                self.doomed[who[:2]] = "CANCELLED", None', '                raise'),
    ("deletion blocks the project for ever", '            self.doomed.pop(who[:2], None)', '            pass'),
    ("project that couldn't be deleted goes on", 'or project in self.doomed or', 'or'),
    ("deletion asks for the time before it stops", '        self.deleting.append(who[:2])', '        self.now()\n        self.deleting.append(who[:2])'),

    ("step of such a run isn't refused", 'if row["container"] in self.halted and not ending and name != "refused"', 'if False'),
    ("pass doesn't end such a run", 'if row["container"] not in self.halted:', 'if True:'),
    ("documents of a run that doesn't exist are written", '                if row is None:\n                    raise Refused("PERMISSION_DENIED")\n                if', '                if row is None:\n                    pass\n                elif'),
    ("written before the clock is asked", '        self.now()\n        # Nobody would', '        # Nobody would'),
    ("runtime without an answer counts as no containers", 'error.containers = None', 'error.containers = []'),
    ('content of an open run is read without a clock', '        self.now()  # Without a clock that can be believed nothing is read.\n', ''),
    ('list without a clock', '        self.now()\n        runs = [row["run"]', '        runs = [row["run"]'),
    ('noting a change calls itself', ' and name not in ENDING:', ':'),
    ('two admissions write at once', 'with self.guard, self.written(who, run, {"input"', 'with self.written(who, run, {"input"'),
    ('time is set by two threads', '        with self.guard:\n            try:\n                now, passed', '        with contextlib.nullcontext():\n            try:\n                now, passed'),
    ("containers of a store without a name aren't named", '                    error.containers = sorted(', '                    sorted('),
    ('every repeated refusal is recorded', 'if (body.get("note"), body.get("actor")) == (note, who.name):', 'if False:'),
    ('refusal of another caller is taken for a repeated one', '(body.get("note"), body.get("actor")) == (note, who.name)', 'body.get("note") == note'),
    ("directory that can't be opened counts as empty", '                    there = None\n', '                    pass\n'),
    # Files and steps
    ("digest isn't checked", "if sha256(content) == digest:", "if True:"),
    ("files aren't checked at acceptance", "                self.load(who, run, kind, files)\n            row", "                pass\n            row"),
    ("document may be missing at acceptance", "if [kind for kind, _, _ in files] != sorted(KINDS):", "if False:"),
    ("documents aren't stored", 'documents = {"observations": observations, "evidence": evidence, "verification": verification}', 'documents = {"observations": observations}'),
    ("file isn't synced", "                            stream.write(content)\n                        os.fsync(handle)", "                            stream.write(content)"),
    ("directory of a run isn't synced", "                    os.fsync(inside)\n                os.fsync(files)", "                os.fsync(files)"),
    ("policy isn't compared", '(row["policy"], binding(row, files)) != (self.policy, approved)', "binding(row, files) != approved"),
    ("deleted rows stay readable in the file", '"secure_delete": "ON"', '"secure_delete": "OFF"'),
    ("one sync less in each commit", '"synchronous": "EXTRA"', '"synchronous": "FULL"'),
    ("unclear commit is always an error", 'if refusal.code != "AUDIT_UNAVAILABLE" or not head or', "if True or"),
    ("dispatch without the lock", "        with self.guard:\n            self.step(who, run, \"dispatched\"", "        with contextlib.nullcontext():\n            self.step(who, run, \"dispatched\""),
)


LIMIT = 120  # Seconds. A defect that makes a test wait forever is found too.


def failing(old, new, module, tests):
    """The names of the tests that fail with this defect."""
    with tempfile.TemporaryDirectory() as place:
        for name in FILES:
            shutil.copy(HERE / name, place)
        (Path(place) / FILES[0]).write_text(SOURCE.replace(old, new))
        try:
            ran = subprocess.run([sys.executable, "-B", "-m", "unittest", "-f", *(f"{module}.{test}" for test in tests)],
                                 cwd=place, capture_output=True, text=True, timeout=LIMIT)
        except subprocess.TimeoutExpired:
            return [f"(no end within {LIMIT} s)"]
        lines = [line.split()[1] for line in ran.stderr.splitlines() if line.startswith(("FAIL: ", "ERROR: "))]
        return lines or (["(the process failed)"] if ran.returncode else [])


def fast(defect):
    sys.path.insert(0, str(HERE))
    loader = unittest.TestLoader()
    modules = [(name[:-3], loader.loadTestsFromName(name[:-3])) for name in reversed(FILES[1:])]
    for module, suite in modules:
        tests = [test.id().split(".", 1)[1] for group in suite for test in group if KILL not in test.id()]
        if found := failing(*defect[1:], module, tests):
            return found[0]


def main():
    missing = [name for name, old, _ in DEFECTS if SOURCE.count(old) != 1]
    if missing:
        sys.exit(f"not exactly once in the prototype: {missing}")
    control = ("no defect", "import collections\n", "import collections\n")
    with concurrent.futures.ThreadPoolExecutor(10) as pool:
        found = list(pool.map(fast, (control, *DEFECTS)))
    if found[0] or failing(*control[1:], "test_storage_prototype", [f"Cases.{KILL}"]):
        sys.exit(f"without a defect this fails: {found[0] or KILL}")
    lines, survived = [], 0
    for (name, old, new), test in zip(DEFECTS, found[1:]):
        if not test:
            test = next(iter(failing(old, new, "test_storage_prototype", [f"Cases.{KILL}"])), None)
        survived += not test
        lines.append(f"{'found' if test else 'NOT FOUND'} | {name} | {test or '-'}")
    lines += ["", f"{len(DEFECTS)} defects, {len(DEFECTS) - survived} found, {survived} not found. "
              f"Python {platform.python_version()}, SQLite {sqlite3.sqlite_version}, Linux {platform.release()}."]
    print("\n".join(lines))
    if sys.argv[1:]:
        Path(sys.argv[1]).write_text("\n".join(lines) + "\n")
    sys.exit(survived > 0)


if __name__ == "__main__":
    main()
