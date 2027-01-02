# Storage cases: TASK-004

Status: **STORE-01 to STORE-53 pass in the prototype. UD-4 is OPEN.** The owner rejected the first report on
2026-12-31. The [revised report](#report) waits for the owner. The rules are in
[UD-4](../decisions/UD-4-persistence.md).

Killing a process shows what happens when the core crashes. It says nothing about a power failure:
for that there is only SQLite's documentation and the honesty of the disk.

| Case | What happens | Expected |
|---|---|---|
| STORE-01 | A run goes through all steps | Every step is there once; the chain is valid; `accepted` can be read back; SQLite reports the settings of UD-4 |
| STORE-02 | Kill the process before, during and after every transaction and every file operation of UD-4 | Each step is there completely or not at all; no `accepted` without its approval and audit event |
| STORE-03 | Kill it right after CP-0, between creating the container and CP-2, and in `stopping` | The next start stops a container by its name; the run is `blocked`, and if a container may have run, its whole reservation is charged with `[ACCOUNTING_UNKNOWN]` |
| STORE-04 | Cancel, revoke or exhaust just before acceptance, and just after; cancel at the same moment from another thread | The first commit wins; the other one finds a different state |
| STORE-05 | Remove or change an event, remove the last one, change the number, state, budget or approval in the run's rows, without making the rest fit | Found; the run can't support a decision |
| STORE-06 | Replace the whole database by an older one | **Not found.** The case documents the limit |
| STORE-07 | The kernel refuses to let a file grow, in every step, also with a statement after SQLite's own rollback. A full disk is STORE-40 | Nothing half written, no new container; the containers still stop, although the order itself ends with `[AUDIT_UNAVAILABLE]` |
| STORE-08 | A marker in a candidate, as a reason to stop and as a result | The marker isn't in the database or the audit, only in the candidate's file. The prototype has no log and no channel for stdout, stderr or `error.message`; those need the engine |
| STORE-09 | Another project of the same tenant, and another tenant, use known IDs and digests to read, list and delete | Refused without saying whether the object exists; the owner's own access works |
| STORE-10 | Equal content in two projects; one expires | Two files; the other one stays |
| STORE-11 | Clock at 30 and 180 days, just before and after; program off during the deadline and the time confirmed | Access refused from the deadline on; files and rows gone after the next start |
| STORE-12 | Kill it between "expired", deletion and "deleted" | The next start finishes the deletion |
| STORE-13 | Files with a name of the core but without a row, at the start and while the program runs; a row whose file is missing or changed | Deleted by the start or the daily pass; `[EVIDENCE_IDENTITY_MISMATCH]` when it is read or accepted |
| STORE-14 | Write a kind of file that isn't in UD-4's table, by the internal function, because no other call takes a kind | `[RETENTION_UNCONFIGURED]` |
| STORE-15 | Start a second coordinator | It stops at once and changes nothing |
| STORE-16 | Damaged database, and a hot journal | `[RECOVERY_BLOCKED]` without a repair; the journal is rolled back |
| STORE-17 | A run waits for approval for 30 days | It ends as `blocked` |
| STORE-18 | The same run is admitted twice at the same time; then a restart | Only one reservation exists, and the restart gives nothing back |
| STORE-19 | A user deletes a project's data before the deadline, also during a run | The run is cancelled first; access refused at once and files gone, or "expired" as long as a step still writes; the answer names the audit metadata that stays, who may read it, and until when |
| STORE-20 | Every state that isn't final, with a daily pass and no restart | Ends as `blocked` exactly 30 days after admission; content refused at exactly 60 days; no step after the deadline |
| STORE-21 | Program off during the deadline | The late end doesn't make the content last longer |
| STORE-22 | A deletion fails halfway; one run can't be handled | Finished by the next pass, "deleted" only once; the other runs aren't held up; the audit stays as long as content is left |
| STORE-23 | The clock jumps, creeps or gives no answer, while running and at a start; exact limits; the operator confirms the time | `[CLOCK_UNCONFIRMED]`, containers stopped, nothing deleted; works again when the clock is right or confirmed |
| STORE-24 | The clock goes back; the stored time is changed; dates in the future | Expired content stays refused, nothing is deleted too early, such runs count as changed |
| STORE-25 | The dates or the state of the content changed, also together with events, also again after it was found | Nothing is deleted because of them; the change stays visible for 180 days from the day it was found |
| STORE-26 | Links, FIFOs, directories and unknown files in the store; content moved away; content without a run | Nothing outside is read or changed, nothing unknown is deleted, everything unknown is named; no "deleted" while something is left |
| STORE-27 | Two stores with the same run on one machine | Neither stops a container of the other |
| STORE-28 | Parts of the store missing or replaced by links; wrong mode or owner; `id` replaced while the core runs | `[RECOVERY_BLOCKED]`; a second coordinator still finds the lock |
| STORE-29 | CP-2, CP-3 and CP-4 while a container runs or the runtime gives no answer | `[CLEANUP_UNCONFIRMED]`, recorded, nothing changes |
| STORE-30 | The runtime fails, or says "stopped" when it isn't; stopping without storage | `blocked`, whole reservation charged; the container is stopped although nothing can be written |
| STORE-31 | Creating the container fails, but it runs | Stopped, `blocked`, whole reservation charged |
| STORE-32 | Use of 1 below, exactly at and 1 above the reservation, before the verifier and at acceptance | Dispatch only below; acceptance up to exactly the reservation |
| STORE-33 | Use that is negative, too large, no whole number or missing | `[ACCOUNTING_UNKNOWN]`, whole reservation charged, no second report; the sum never falls |
| STORE-34 | Acceptance with a wrong approval or policy | Refused, and the audit names who, when and why |
| STORE-35 | A whole run removed or added | `[RECOVERY_BLOCKED]`, nothing deleted |
| STORE-36 | Changes in which count, rows, events and hashes fit; a run set one step back | **Not found.** The case documents the limit |
| STORE-37 | Each of the five kinds of content: read, changed, removed, from other projects, after a restart, after the deadline | Digest in the row and the audit; refused when different, foreign or expired; all gone at the deadline |
| STORE-38 | The three documents of CP-3 on a full disk; one of the five missing at acceptance | All three or none; refused |
| STORE-39 | A new store: order of `fsync`; interrupted at each one | Complete, or it never starts |
| STORE-40 | No space left on a small real file system, in every step | Like STORE-07 |
| STORE-41 | The start after a crash is killed too | The start after that is in a permitted state |
| STORE-42 | Somebody writes to the database between the check and the write of a step | They have to wait |
| STORE-43 | Rows about files removed or changed; a changed row put back; numbers of the budget changed | No file is deleted; it stays found; the largest amount that any row or event names is charged |
| STORE-44 | A trigger in the database; an event that can't be read | `[RECOVERY_BLOCKED]`; the containers of that run still stop and other runs go on |
| STORE-45 | Database of another store, a copied store, a second name for the database, a FIFO as journal | `[RECOVERY_BLOCKED]`, and no container of the original is stopped |
| STORE-46 | Answers of the runtime that are no list of names; stopping while other work holds the lock; several runs on a full disk; a container that comes back | Not confirmed; every container stops, and the pass tries again |
| STORE-47 | From the code review: the clock jumps while a container runs; a changed run can't be ended; two admissions of one run at once; `id` is lost; the same refusal again and again; a directory can't be opened once | The container stops and nothing is read; the pass goes on; one file at a time; the containers are named; recorded once; the audit says "unknown" instead of "missing" |
| STORE-48 | From the review of STORE-47: the pass stopped a container because of the clock or the number of runs, then all is well again; documents for a run that doesn't exist; writing without a clock; `id` with another name | The run ends with `[ACCOUNTING_UNKNOWN]` and its result doesn't count; nothing is written; the containers are named, or it says that nobody knows |
| STORE-49 | From the review of STORE-48: the runs, or one of them, can't be read during the pass; no list of containers, or two that differ; a user stops such a run; documents of a run that has ended; an order to stop a run that doesn't exist yet; a changed row that names a container of somebody else; a container that starts after such a pass | Containers stop, only those of the run if only one can't be read; the whole reservation is charged; nothing is written; the run can be admitted later; the other container isn't touched; the new container counts |
| STORE-50 | From the automatic review of the pull request: the clock is refused outside the pass; a file appears while the run's content is being deleted; a second report right after a wrong one | The containers stop at once; the run stays "expired"; the second report is refused |
| STORE-51 | From the last reviews: a store that was closed is used again; a run can't be read while files without a row are deleted; the audit or the list shows a changed run, then the row is put back; a report with a wrong use and something else wrong | It stops no container, because another coordinator may own them; the other directories are still cleaned up; the change stays found; no second report replaces it |
| STORE-52 | From the review before the merge: a report with a wrong use while nothing can be written, the runs don't fit or the clock is refused; an event with a number that can't grow; a closed store writes | No second report replaces it. A run without a container goes on, unless its row can't even be read; then it can't be accepted any more; `[RECOVERY_BLOCKED]`, and other runs stay readable; nothing is written outside the store |
| STORE-53 | An order to stop a run that waits for approval, or to delete its project, can't be written: full disk, locked database, refused clock, or the core dies before it writes. Then it crashes or closes, and starts again. Also: the order is repeated; it arrives while the store closes; the mark can't be written or removed; the start after a crash fails or is killed; the run's row was changed; two deletions at once; the order is for a run that has ended or doesn't exist; the pass runs in between | The run can't be accepted, neither before nor after the start; it ends as `blocked` with `[INTERRUPTED]`. After closing in order with nothing left to write, runs go on waiting. Without the mark no start. An order that comes too late for the mark is refused as `closed` |

Restoring from a backup isn't tested, because there are no backups. REQ-007.9 and REQ-009.9 stay MISSING.

## Report

Revised on 2026-12-31, and on 2027-01-02 for STORE-53. It replaces the report of 2026-12-30, which the owner rejected.

**Result:** the repaired prototype passes all cases, and the storage design can meet the requirements below with
SQLite and local files. UD-4 stays open until the owner accepts this and decides the
[new rules](../decisions/UD-4-persistence.md#waiting-for-the-owner).

Prototype: [storage_prototype.py](../../../../scripts/verification/execution-isolation/storage_prototype.py),
Python standard library only, synthetic data. Run with Python 3.13, SQLite 3.55.0 and ext4 on Linux 6.18, as
root, which only STORE-40 needs:

```sh
cd scripts/verification/execution-isolation
rtk proxy python3 test_storage_prototype.py   # STORE-01 to STORE-19 and STORE-41, about 1 minute
rtk proxy python3 test_storage_repairs.py     # STORE-20 to STORE-53, about 15 seconds
rtk proxy python3 storage_defects.py ../../../.workflow/execution-isolation-storage/storage-defects.txt  # about 7 minutes
```

`rtk` wasn't installed where this ran, so the commands ran without it.

| | Before the repair | Now |
|---|---|---|
| The 40 older tests | 40 pass | 40 pass, [adapted](#changes-to-the-older-tests) |
| The 133 new tests | 123 fail against the prototype of commit `7c358cf` | 133 pass |
| Killed at each system call | about 1,750 calls, 203 in a commit | about 2,720 calls, 232 in a commit; the recovery after it was killed too, about 2,690 times |
| Planted defects | [withdrawn](#planted-defects) | 195 of 195 found |

The same four files were changed again on 2027-01-02 for STORE-53, which the owner asked for. Of its 31 tests, 22 fail, and one more depending on the timing,
against the prototype of commit `26274ad`.

The ten new tests that passed before are STORE-30 without storage, STORE-40, STORE-42, the last one of STORE-49, one of
STORE-52 and five of STORE-53. They keep what already worked. One of the 123 makes the old prototype crash instead of failing. Some of the 123 fail before only because a function didn't exist yet, such as
confirming the time.
To repeat it, put `storage_prototype.py` and `test_storage_prototype.py` of that commit and today's
`test_storage_repairs.py` into one directory and run the last one there.

### Findings and repairs

"Before" is what the prototype of commit `7c358cf` did. "R" marks what five independent reviews of the first repair
found, "C" what the code review after them found, and "I" what independent reviews of the repairs of "C" found, and of the repairs after those, and "G" what the automatic
review on GitHub found. There, "before" is the version that they read.

| Finding | Requirement | Root cause | Repair | Cases |
|---|---|---|---|---|
| Runs that never reached approval stayed open. After 400 daily passes their input was still readable | 7.6, 7.7 | Only runs with results had a deadline while the core ran | Every run ends 30 days after admission | STORE-20, 21 |
| An end date set back 181 days erased the run and its audit without an error | 9.4, 10.4 | Deletion trusted a row that was never compared with the chain | A changed run is noted, and its periods begin again | STORE-25 |
| One start with a clock 181 days ahead deleted everything | 7.6 | Any clock was believed | Limits and confirmation by the operator | STORE-23, 24 |
| R: many small clock changes added up; a stored time in the future deleted early | 7.6 | Each change was compared only with the one before | Compared with the time that has passed; the clock itself has to reach the deadline | STORE-23, 24 |
| R: removing or changing rows about files, or the state of the content, deleted the files | 9.4 | The pass deleted what no row named, also for changed runs | A changed run keeps all files until its period ends | STORE-43 |
| R: a found change could be put back, and the run was accepted | 9.4, 10.4 | Finding it left no trace | It is noted at once | STORE-43 |
| A link in the store made the pass delete files outside; an unknown entry stopped the pass and the start | 7.1 | Paths were followed, and everything without a row was deleted | Handles instead of paths, no links, only names of the core | STORE-26 |
| R: "deleted" although content had been moved | 7.8 | A missing file counted as deleted | "Expired" until nothing is left; missing files are named | STORE-26 |
| A second store stopped the containers of the first | 7.1 | Container names didn't name the store | They do now | STORE-27 |
| R: a copied store, another database or a replaced lock file was accepted | 7.1, 10.3 | Nothing tied the parts of a store together | Name in both places, inode, lock on the directory | STORE-28, 45 |
| A run was accepted while both of its containers ran | 10.12 | The store trusted its caller | It asks the runtime itself at CP-2, CP-3 and CP-4 | STORE-29 to 31 |
| R: an empty text as the answer counted as "no containers"; `stop` waited for other work; a full disk kept some containers alive | 9.6, 10.12 | The form of the answer wasn't checked; stopping came after the lock and the storage | Only a list of names counts; stop first, then write | STORE-46 |
| The verifier started after 1,000 of 100 was used. Use of -950 made the run acceptable again | 3.4, 3.5, 3.8 | Dispatch didn't look at the budget, and use wasn't checked | Checked at both; the sum never falls | STORE-32, 33 |
| R: an uncertain cleanup or a changed row could be charged too little | 3.9, 3.10 | The caller's number or the changed row counted | Whole reservation, or the largest known amount | STORE-33, 43, 46 |
| A refused acceptance left no trace | 9.2 | Refusals were rolled back with their step | An event of its own | STORE-34 |
| A whole run removed from the database wasn't noticed | 9.4 | A chain can't show that it is missing | The database counts its runs | STORE-35 |
| Evidence and verification documents were never stored | 7.6, 9.2 | The first prototype left them out | Part of CP-3, the approval and the audit | STORE-37, 38 |
| C: a clock jump left containers running and open runs readable | 9.6, 7.6 | Only the pass and ended runs looked at the clock | Every read looks; the first refusal stops all containers | STORE-47, 50 |
| C: a changed run in a damaged database made the core call itself without end | 9.6 | Noting the change was a step that noted changes | Not for the steps that end a run | STORE-47 |
| C: a crash during two admissions of one run left content without a deadline | 7.6 | Both wrote their file first | One admission at a time | STORE-47 |
| C: a slow thread could set the time back, so a sound run counted as changed (found by reading) | 9.4 | No lock around the time | Lock | STORE-47 |
| C: a store without `id` left its containers running and said nothing | 9.6 | The name was only there | They are named; stopping them is up to the operator | STORE-47 |
| C: each repeated refusal made the audit longer and all work slower | 9.2 | No limit | Once for each caller and reason until the next step | STORE-47 |
| C: the audit could call files missing that were there | 7.8 | Any error counted as an empty directory | "Unknown" | STORE-47 |
| I: after a clock jump the pass stopped a container, and its partial result could still be accepted | 3.9, 10.12 | The pass left no trace of it. The repair of "C" made this possible | Such a run ends, with its whole reservation charged | STORE-48 |
| I: a wrong number of runs kept all containers running | 9.6 | The pass gave up before it stopped any | It stops them first | STORE-48 |
| I: a crash while documents of a run that doesn't exist were written left content without a deadline | 7.6 | Files came before the check | The run is checked first, and the clock too | STORE-48 |
| I: with a damaged `id`, or without an answer from the runtime, nothing was said about containers | 9.6 | Only a missing `id` was covered | Named in every such case; "unknown" isn't "none" | STORE-48 |
| I: with a damaged table of runs, or one run that can't be read, containers kept running | 9.6 | The pass gave up, or counted the run as active | It stops all, or those of that run | STORE-49 |
| I: documents of a run that ended long ago could stay without a deadline after a crash | 7.6 | The pass could delete the run in between | Refused before anything is written | STORE-49 |
| I: an order to stop a run that didn't exist blocked its later admission | 9.6 | The order was remembered for a run that wasn't there | Forgotten at the admission | STORE-49 |
| I: a user who stopped such a run could have it charged too little, and the refusal of its result wasn't recorded | 3.9, 9.2 | The user's number counted; the record was refused too | Whole reservation; recorded | STORE-49 |
| I: without a list of containers the pass stopped none; two lists could differ, so a partial result counted | 9.6, 10.12 | It relied on the list alone, and asked twice | The names of both containers of every run; one list | STORE-49 |
| G: the audit could say "deleted" while a file was still there | 7.8 | A step that came too late created it after the list was made | "Deleted" only if the directory is gone | STORE-50 |
| G: a second report could replace a wrong one | 3.9 | The lock was free between the refusal and the end | One lock for both | STORE-50 |
| I: a store that was closed stopped containers of the next coordinator, whose partial result then counted | 9.6, 10.12 | Stopping didn't ask for the lock | Only with the lock | STORE-51 |
| I: one run that can't be read kept files without a row in all other directories | 7.6 | The pass gave up | It goes on and reports it | STORE-51 |
| G: the audit and the list didn't note a change, so the row could be put back and the run accepted | 9.4, 10.4 | Only other reads noted changes | Every read notes it | STORE-51 |
| G: a report with a wrong use could be replaced if its container was still there, or something else was wrong too | 3.9 | Another refusal came first | The use is checked first | STORE-51 |
| I: a report with a wrong use could be replaced if it couldn't be noted at that moment | 3.9 | The refusal of the storage came first | Checked before all else; the run is remembered as one to end | STORE-52 |
| I: one event with a too large number made the list of the whole project fail | 9.4 | The error wasn't one of the database | The table limits the number; the error counts as damage | STORE-52 |
| I: a store that was closed wrote an input into the current directory | 7.1 | Without a handle, names mean that directory | Refused | STORE-52 |
| An order to stop that couldn't be written was forgotten at a restart, and a run that waits for approval could then be accepted. A deletion of a project with the clock refused was forgotten at once | 3.6, 3.8, 9.6 | The order was only in memory, or nowhere | The store is marked as open before it takes orders; a start that finds the mark ends all open runs | STORE-53 |
| I: an order for a run that had ended or never existed could end the waiting runs of every tenant | 7.1 | Any order that failed kept the mark | Only orders for runs that haven't ended | STORE-53 |
| I: an order for a changed run was forgotten, so its row could be put back and the run accepted; the same after two deletions at once | 9.4, 10.4 | What the row said was believed; the two shared one entry | The order stays; each deletion has its own entry, and nothing is admitted to the project until all have ended | STORE-53 |
| I: an order that arrived while an acceptance was asking the runtime was ignored | 3.8 | The acceptance looked for orders only once, at its beginning | It looks again right before its commit | STORE-53 |
| I: a changed run that the pass couldn't end was forgotten | 9.4, 10.4 | It wasn't entered as an order | It is now | STORE-53 |
| I: a deletion kept all content if a run of another project was missing, and kept others waiting while it stopped containers | 7.8 | The repair before checked too early, and held the lock too long | It deletes first and reports afterwards; one lock for each run | STORE-53 |
| C: an order that failed once cost everybody the runs that wait, also if the disk was fine again | 3.6, 9.6 | Only the caller could repeat it, and nobody the core's own | The daily pass tries again | STORE-53 |
| C: an order for a run that was renamed was forgotten by closing, or by an admission that failed | 9.4 | It was compared only with names that exist; it was removed before the commit | A changed run keeps the mark as long as an order is left; removed after the commit | STORE-53 |
| C: an unclear commit of the mark ended all runs that wait (found by reading) | 9.6 | The result wasn't read back | It is read back | STORE-53 |
| I: an order that came while the store closed got the same answer as one that is remembered | 3.8 | No answer of its own | `closed` | STORE-53 |
| The `fsync` of a new store wasn't tested | 9.1 | No case for it | Case, also with interruptions | STORE-39 |

### Changes to the older tests

No check was removed. These changed:

- **Weaker:** they switch off the limits for the clock, because they jump by up to a year. So STORE-11 deletes
  after a year off without a confirmation, which the default doesn't. The new cases use the defaults.
- **Other rule:** STORE-13 uses names like those of the core. Files with other names aren't deleted any more.
- **Adapted:** five files per run instead of three, clocks that don't go back, how files are listed, and how a store
  is put back or copied.
- **Stronger:** the start after each kill is killed too. After a kill no run may wait for approval any more.

The expected results of STORE-04, 05, 07, 08, 11, 13, 14, 18 and 19 now say only what the tests check.
The largest gap was STORE-08: it promised stdout, stderr and logs, which the prototype doesn't have.

### Planted defects

The number in the first report, 85 of 87, is **withdrawn**: the list wasn't kept, so nobody can check it.
The definitions are now in [storage_defects.py](../../../../scripts/verification/execution-isolation/storage_defects.py)
and the results in [storage-defects.txt](../../../../.workflow/execution-isolation-storage/storage-defects.txt). All 195 are found, 194 by a named test and one
because a test didn't end within 2 minutes. Among them are the three
that were missed before: `BEGIN` without `IMMEDIATE`, a new store without `fsync`, and a budget used up exactly.
The author of the prototype and the reviewers chose the defects, so this shows that these mistakes are noticed, not
that every mistake is.

### What this shows, and what it doesn't

- **The prototype** shows that the rules of UD-4 fit together and survive crashes of the process, refused writes and
  a full disk.
- **Real containers** are still to come (UD-1). Here they are files. The runtime has to list stopped and created
  containers too.
- **The Rust code** has to pass all cases again. It isn't started.
- **A release** needs more: backups and tested restores (REQ-007.9, REQ-009.9) stay MISSING.
- **Power failure isn't tested.** The tests check that each `fsync` is there and in which order. For the rest there is
  SQLite's documentation of [`synchronous`](https://www.sqlite.org/pragma.html#pragma_synchronous).
- **Who the caller is** isn't checked; the budget is a single number.
- **What the audit can't find** is in [UD-4](../decisions/UD-4-persistence.md#what-the-audit-proves), with STORE-06
  and STORE-36.
- **After a crash** no run that waits for approval goes on ([UD-4](../decisions/UD-4-persistence.md#orders-to-stop-that-cant-be-written)).
  An order that no coordinator has taken isn't known to anybody but its caller.

### For the Rust code

- Once a run is known to have been changed, nothing in its rows may decide anything: not its state, dates, files or
  numbers.
- An event that is written for a changed run must not repair its chain.
- The daily pass has to know the files that are being written before it lists the directory, and may list
  it only once.
- `INSERT OR REPLACE` on a run deletes its row first, and with it all its events and files.
- Another thread on the same connection sees a step before it is committed. Reading needs the lock too.
- SQLite notices a damaged page only when it reads it again. So reading can fail at any time.
- Stopping comes before everything that can wait or fail.
- An order to stop is entered before it waits for any lock, and the entry goes only when `stopping` is committed.
