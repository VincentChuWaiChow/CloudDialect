# Storage cases: TASK-004

Status: **STORE-01 to STORE-19 pass in the prototype.** The [report](#report) waits for the owner. The
rules are in [UD-4](../decisions/UD-4-persistence.md).

Killing a process shows what happens when the core crashes. It says nothing about a power failure:
for that there is only SQLite's documentation and the honesty of the disk.

| Case | What happens | Expected |
|---|---|---|
| STORE-01 | A run goes through all steps | Every step is there once; the chain is valid; `accepted` can be read back; SQLite reports the settings of UD-4 |
| STORE-02 | Kill the process before, during and after every transaction and every file operation of UD-4 | Each step is there completely or not at all; no `accepted` without its approval and audit event |
| STORE-03 | Kill it right after CP-0, between creating the container and CP-2, and in `stopping` | The next start stops a container by its name; the run is `blocked`, and if a container may have run, its whole reservation is charged with `[ACCOUNTING_UNKNOWN]` |
| STORE-04 | Cancel, revoke or exhaust just before acceptance, and just after | The first commit wins; the other one finds a different state |
| STORE-05 | Remove or change an event, remove the last one, change the number, state, budget or approval in the run's rows | Found; the run can't support a decision |
| STORE-06 | Replace the whole database by an older one | **Not found.** The case documents the limit |
| STORE-07 | Disk full in every step, also with a statement after SQLite's own rollback | Nothing half written, no new container; stopping still works |
| STORE-08 | A marker in the worker's stdout, stderr, `error.message` and in a file name | The marker isn't in the database, the audit or a log; a candidate containing it is only in its run's directory |
| STORE-09 | Another project of the same tenant, and another tenant, use known IDs and digests to read, list and delete | Refused without saying whether the object exists; the owner's own access works |
| STORE-10 | Equal content in two projects; one expires | Two files; the other one stays |
| STORE-11 | Clock at 30 and 180 days, just before and after; program off during the deadline | Access refused from the deadline on; files and rows gone after the next start |
| STORE-12 | Kill it between "expired", deletion and "deleted" | The next start finishes the deletion |
| STORE-13 | Files without a row, at the start and while the program runs; a row whose file is missing or changed | Deleted by the start or the daily pass; `[EVIDENCE_IDENTITY_MISMATCH]` |
| STORE-14 | Store a kind of data that isn't in UD-4's table | `[RETENTION_UNCONFIGURED]` |
| STORE-15 | Start a second coordinator | It stops at once and changes nothing |
| STORE-16 | Damaged database, and a hot journal | `[RECOVERY_BLOCKED]` without a repair; the journal is rolled back |
| STORE-17 | A run waits for approval for 30 days | It ends as `blocked` |
| STORE-18 | The same run is admitted twice at the same time; restart in between | Only one reservation exists, and the restart gives nothing back |
| STORE-19 | A user deletes a project's data before the deadline, also during a run | The run is cancelled first; files gone and access refused at once; the answer names the audit metadata that stays, who may read it, and until when |

Restoring from a backup isn't tested, because there are no backups. REQ-007.9 and REQ-009.9 stay MISSING.

## Report

Prototype: [storage_prototype.py](../../../../scripts/verification/execution-isolation/storage_prototype.py),
Python standard library only, synthetic data. Run on 2026-12-30 with Python 3.13, SQLite 3.55.0 and ext4 on
Linux 6.18:

```sh
rtk proxy python3 scripts/verification/execution-isolation/test_storage_prototype.py
```

**Result:** all cases pass.

- **Killed:** one program goes through a restart after a crash, an accepted run, a cancelled run and both
  deadlines. It was killed at each of its roughly 1,750 system calls, about 200 times in the
  middle of a commit. Every time the next start brought the store into a permitted state.
- **Disk full:** the kernel refused the writes, in every step and at six different positions.
- **Do the tests notice a mistake?** 87 defects were put into the prototype one at a time. The
  tests found 85. The other two change nothing that can be observed: `BEGIN` without `IMMEDIATE`, because
  there is only one connection, and one check that repeats another.

**What it changed in UD-4:** no temporary name for files, because a random name does the same with one step
less. Containers are now stopped before the database is checked. New rules for dispatch and stop, for an
order to stop that can't be written, for the first creation of the store, and for who may open it.

**For the Rust code**, from mistakes made or nearly made here:

- Once a run is known to have been changed, its stored state may not decide anything. Here it kept a
  container alive and the content undeleted.
- An event that is written for a changed run, such as its end or its expiry, must not repair its chain.
- The daily pass has to know the files that are being written before it lists the directory, and may list
  it only once.
- `INSERT OR REPLACE` on a run deletes its row first, and with it all its events and files.
- Another thread on the same connection sees a step before it is committed. Reading needs the lock too.
- SQLite notices a damaged page only when it reads it again. So reading can fail at any time.

**What it doesn't show**

- A power failure. The tests only check that each `fsync` is there, and in which order.
- An older database is accepted (STORE-06). The next start even deletes the newer files, because no row
  names them.
- If somebody changes the date on which a run ended, its content is deleted at the wrong time. The change is
  found, but nothing else says when the run ended.
- Containers are files here, the budget is a single number, and nobody checks who the caller is.
