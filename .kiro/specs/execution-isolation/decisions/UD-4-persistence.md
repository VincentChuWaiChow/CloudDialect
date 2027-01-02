# UD-4: SQLite and files on one machine

Status: **OPEN**. The owner [decided](README.md) on 2026-12-28 and rejected the first report on 2026-12-31.
This text holds the repaired rules. What is new in them [waits for the owner](#waiting-for-the-owner). TASK-004.
REQ-007, REQ-009, REQ-010; DES-007, DES-009, DES-010.

One coordinator process owns one SQLite database and one directory of files, on a local file system.
It locks the store's directory as long as it lives; a second coordinator doesn't start. Only its user may open
the directory (mode 0700). The operator creates the store once; the core never creates a database by itself.
The file `id`, written last, names the store and the inode of its directory. The database holds the same name.
If one of them doesn't fit, the core doesn't start: a copy of a store isn't that store. With a missing or wrong name
the core can't know which containers are its own. So whenever it doesn't start because of `[RECOVERY_BLOCKED]`, it names
all that still run and start with `clouddialect-`, or says that the runtime didn't answer.

## What is stored, and for how long

"The run ends" is the moment its terminal state is committed. The database holds no content, only
identities, digests, states, numbers and reasons from a fixed list.

| Data | Where | Kept |
|---|---|---|
| Admitted input, with the test programs for the verifier | File | 30 days after the run ends |
| Candidate | File | 30 days after the run ends |
| Observations, evidence and verification documents (Spec 1 formats) | File | 30 days after the run ends |
| Run and attempt with state, bindings and policy revision; this is also the checkpoint | Database | 180 days after the run ends |
| Budget reservations and use | Database | 180 days after the run ends |
| Audit events, approvals, deletions | Database | 180 days after the run ends |
| Raw stdout and stderr, `error.message`, crash dumps | Never stored | |
| Workspace of a container | Never stored; it is memory | |
| Credentials, prompts, model answers | Never stored; there are none | |
| Caches, retrieval indexes, exports, backups | Never stored; version 1 doesn't create any | |

Anything not in this table can't be stored: `[RETENTION_UNCONFIGURED]`. A copy that a user makes of
data they may read is outside this policy. A new kind of data needs a new row and the owner's yes.

**Runs that don't end by themselves.** At its start the coordinator ends every run that hasn't ended
as `blocked`, whatever its state. Only a run that waits for approval may go on, and only if the last coordinator
[closed in order](#orders-to-stop-that-cant-be-written). 30 days after admission every
run ends as `blocked`, whatever its state and also while the coordinator keeps running; from that moment on no
step is possible. If the program was off, the end is late, but the 30 days for the content still count from the
30th day at the latest. So no content is readable for more than 60 days after admission, and the files go at the
next pass. Longer than that: the time the program is off or waits for a confirmed clock, and
[changed runs](#what-the-audit-proves).

**Deletion.** From the deadline on, access is refused. The files go at the next daily pass or the next
start, whichever comes first. The audit then says that the content is gone and still names its digest. It says
"deleted" only when nothing is left in the run's directory, and names files that weren't there any more. Until
then the run stays "expired", every pass tries again, and its audit isn't deleted either.
If a user deletes a project's data earlier, its active runs are cancelled first; then the same happens
at once. Until all of them are stopped, the project admits no run. If that can't be written, it is an [order to stop that can't be written](#orders-to-stop-that-cant-be-written).
No approval can come in between. The answer names what stays: the audit metadata, who may read
it, and until when (REQ-007.8).
"Deleted" means unlinked, and for the database `secure_delete=ON`. It doesn't mean that a disk can't be
read with special tools.

**Clock.** Dates decide what is deleted, so a wrong clock must not decide alone. While the core runs, its clock
may differ by at most **1 hour** from the time that has really passed. At a start it may be at most 1 hour
behind the last recorded step or pass, or **7 days** ahead of it. Otherwise it is `[CLOCK_UNCONFIRMED]`:
nothing is read, written or deleted until the clock is within the limit again, or until the operator confirms the time
at a start. The first step, read or pass that notices it stops all containers of the store. The time for
dates and refusals never goes back. A file is deleted only when the clock itself has reached the deadline too.
A run with a date in the future counts as changed.

## Scope

Every key starts with tenant and project, taken from the authenticated caller and never from an ID in
the request. Each run has its own directory, with names chosen by the core. Equal content isn't
shared, not even between projects of one tenant. Container names hold the name of the store, and the core never
stops a container of another store. The only parts of the store that a container sees
are its read-only mounts listed in [UD-1](UD-1-isolation.md#settings).

## Order of events

Every step below is one transaction with `BEGIN IMMEDIATE`. It names the state it expects; if the
state differs, nothing is written. State, audit event and budget always change together.

| Step | In one transaction | Only afterwards |
|---|---|---|
| Admission (CP-0) | Run, attempt, bindings, the whole budget reserved, audit event | |
| Dispatch (CP-1) | The intent, with the name that the container will have | The container is created |
| Work done (CP-2) | Digest of the validated candidate, use of the budget including the validation, cleanup confirmed | Verification may start; it has its own dispatch step |
| Verified (CP-3) | Digests of the observations, the evidence and the verification document, result per obligation, use, cleanup confirmed | Approval may be asked for |
| Accepted (CP-4) | Approval, all bindings, policy, budget and cleanup checked again, `accepted` | The caller is told |
| Cancelled, revoked, exhausted | `stopping`; from now on acceptance fails, because it expects another state | The container is stopped, then the terminal state is written |

Whichever is committed first wins. After an unclear error the core reads the row back and never
simply repeats the write.

- **Cleanup is confirmed** only by a list of all containers, also stopped ones, in which both containers of the
  run are missing. An error, another kind of answer, or the runtime's word that it stopped one isn't enough.
  CP-2, CP-3 and CP-4 each ask again. Without confirmation the step is refused with `[CLEANUP_UNCONFIRMED]`.
- **Budget.** Use is a whole number of at least 0, and its sum never falls. A container starts only if something
  is left: use below the reservation. Acceptance starts nothing, so use up to exactly the reservation is enough.
  A report that is no such number ends the run with `[ACCOUNTING_UNKNOWN]` and charges the whole reservation; so
  does a cleanup that isn't confirmed. A later report can't replace it.
- **Refusals** of dispatch, CP-2, CP-3 and CP-4 for a wrong identity, budget, cleanup or deadline are audit events
  with their code, once for each caller, step and code until the next step. A second cause with the same code isn't seen. Otherwise repeating an order could fill
  the disk. An order that only came too late isn't recorded.
- **Waiting for approval** is the state `verifying` with recorded results. `committing` is never stored,
  because CP-4 is one transaction.
- **Dispatch and stop exclude each other.** One lock covers the intent and the creation of the container.
  Otherwise a stop in between finds no container, and then one starts for a run that has ended.
- **Stopping doesn't need the database.** Container names follow from tenant, project, run and role, and
  start with `clouddialect-` and the name of the store. An order to stop always stops both containers of the run,
  whatever its row says. It does so at once, before it waits for other work, and again after `stopping`. The daily
  pass stops containers of this store that no active run uses. So a damaged or changed database never keeps a container alive for longer than a day.
- **If the clock isn't confirmed, or the pass can't read the runs,** the core stops all containers of the store, and if it can't
  check one run, those of that run. Without a list from the runtime it orders both containers of every run
  to stop, by the names that follow from the run and not those in its row. Only if the database can't be read either
  it can't stop any, and the next pass tries again. What they did so far is partial. So their runs can't go on and end with `[ACCOUNTING_UNKNOWN]` and the whole reservation at the
  next pass that works. That is also so if another program locks the database for longer than SQLite waits.

### Orders to stop that can't be written

If `stopping` can't be written, the containers are stopped anyway, the caller gets an error, and the core refuses every
further step of this run except stopping it. The reason may be a full disk, a locked database or a clock that isn't
confirmed, so the order itself can't be relied on to reach the disk. Instead the database says beforehand that there may be one:

- **The mark.** The last thing a start does is to commit the mark "open". If that fails, the core doesn't start. So it
  is always on the disk before the first order can arrive.
- **Closing in order** removes the mark, unless there is an order to stop, not yet written, for a run that hasn't ended.
  An order counts from the moment it arrives, also while it waits for other work: no acceptance goes through that isn't
  being committed already. If the mark can't be removed, or the runs can't be read, it stays. As long as an order is
  left, it also stays for any changed run, because that may be the one that the order means, under another name.
- **A start that finds the mark** ends every run that hasn't ended, in all projects, also those that wait for approval:
  these become `blocked` with `[INTERRUPTED]`. It can't know which run the order was for, and the crash may have come
  before the order could be written. The mark stays until all of them have ended.
- **Repeating the order** helps: once it is written, or the run has ended, nothing is left to remember. The daily pass
  repeats an order for a single run too, with the same reason and use.
- **What a row says ends no order** if the row was changed, or if a run is missing. Otherwise somebody could put it back.
- **Deleting a project's data** is an order to stop all its active runs. If its runs can't be read, or any run of the store is
  missing, every step in this project is refused, also admissions, until the deletion is repeated or the core starts
  again. A deletion that can't read the runs doesn't know their containers and stops none; an order to stop one run does.
- **The core's own orders** count too, such as the end of a run after a report with a wrong use.

Once the core has begun to close, it answers a new order with `closed`: nobody has taken it, and the caller has to give it
to the next coordinator. The same goes for an order while no coordinator runs.

## Files

- **Write:** a new file in the run's directory, with a random name that is never used again; `fsync` the
  file, its directory and the parent; then commit the row with name and digest. So a row never points to
  a file that isn't complete, and two steps at once can't replace each other's file.
- **Only inside the store:** files are opened relative to the open directory and links are never followed. The
  core deletes only regular files with the form of its own names in directories with such a name. Anything else
  stays, stops nothing, and is reported by the pass.
- **Read:** check the digest every time. Missing or different content is `[EVIDENCE_IDENTITY_MISMATCH]`
  and can't support a decision.
- **Expire:** commit "expired", delete the files, `fsync` the directory, commit "deleted".
- **Start:** with the lock held and before any run: stop left-over containers, check the database, its tables
  and the clock, end runs as described above, finish begun deletions. Files without a row are deleted at the
  start and by the daily pass, unless a step that is still going on writes them. Two exceptions: a changed run
  keeps all its files until its period has ended, and a directory without a run is reported instead
  if it holds more than one file, because a crash leaves only one: documents are written only for a run that exists and hasn't ended.
- **New store:** database, then its directory, then `id`, then both directories again, each with `fsync`. A store
  without `id` never starts.

## Failures

| Event | Behavior |
|---|---|
| Disk full, or any error while writing | `ROLLBACK`, no new container and no acceptance: `[AUDIT_UNAVAILABLE]`. Stopping containers never waits for the disk. SQLite may already have rolled back by itself, so nothing is written until the state has been read back. Deleting needs some space too: below a minimum of free space no run is admitted. The minimum is set together with the real limits. |
| Crash of the core or the machine | SQLite rolls back at the next start. Nobody touches the `-journal` file. Every run that hasn't ended ends as `blocked`, also one that waits for approval; if its use is unknown, its whole reservation stays charged. |
| The container can't be created, or nobody knows | It is stopped, the run ends as `blocked` with `[ACCOUNTING_UNKNOWN]`, and the caller gets `[ISOLATION_UNAVAILABLE]`. |
| At a start the runtime doesn't say which containers exist | `[CLEANUP_UNCONFIRMED]`: the core doesn't start. |
| Database damaged (`integrity_check`, `foreign_key_check` or `SQLITE_CORRUPT`), with other tables or triggers, or with a run missing or too many | `[RECOVERY_BLOCKED]`. The core doesn't repair and doesn't start with an empty database by itself. |
| Disk lost | The history is lost. Nothing brings it back, because there are no backups. |

**Settings:** `journal_mode=DELETE`, `synchronous=EXTRA`, `foreign_keys=ON`, `STRICT` tables. With
`FULL` instead of `EXTRA`, the last transaction can be lost after a power failure
([source](https://www.sqlite.org/pragma.html#pragma_synchronous)). No WAL: one process gains nothing
from it.

## What the audit proves

Each run has its own chain of events, each with the hash of the one before. The row of the run holds
their number and the last hash. Each event also holds the state, bindings, budget and approval that its
step leaves behind; at the start and before acceptance the core compares them with the rows. This finds
missing, changed or cut-off events and changed rows within a run (REQ-009.4). Such a run ends as `blocked`
with `[RECOVERY_BLOCKED]`, and its whole reservation stays charged. Its chain is never continued, so no
later event can make the changed rows look valid; its stored state means nothing any more. That includes its
dates: the core stops its containers, notes the change at once, also when it was only read, and counts both
periods from that day. So no changed date deletes anything, and putting the rows back doesn't help. Changing a run
again and again keeps its content longer than 60 days. After 180 days all rows of a run go in one transaction,
so no chain is ever cut.

**A whole run** has no chain left that could show its removal. So the database also counts its runs. If the number
doesn't fit, it counts as damaged.

**What this can't find.** The hashes have no key and nothing outside the store knows them. The operator's account on
the host is trusted; the checks are for damage, mistakes and partial changes. They don't find:

- an older copy of the whole database in the same directory, or a run set back to an earlier step by removing its
  last events and changing its row to fit;
- a run that was renamed and later gets its name back, after another run was admitted under it;
- a change that is put back after a start that found it, but couldn't write that because the disk was full;
- a removed run, if the count is changed too;
- any other rewrite in which rows, events and hashes fit.

Workers can't reach the store at all. Refused requests from other projects aren't recorded, because there is no run
of the caller that they could belong to.

## Waiting for the owner

These rules are new or changed since the decision of 2026-12-28. The prototype follows them, but nobody has approved
them yet.

1. **Clock:** 1 hour while running and at a start, 7 days ahead at a start. After a week off the operator has to
   confirm the time. A wrong clock within these limits can still delete up to 7 days early at each start.
   A clock that is off by more than 1 hour ends all runs whose containers are working, with their whole reservation
   charged.
2. **Changed runs** count their periods from the day the change was found. The alternative is to delete them by a date
   that nobody can trust.
3. **A run that is missing or too many** blocks the whole store, like any other damage. No repair exists.
4. **Unknown entries** stay and are reported, so content that somebody moved by hand has to be removed by hand.
5. **CP-3** stores the evidence and the verification document together with the observations, so that the approval is
   for all of them.
6. **After a crash no run waits for approval any more.** The owner asked for a repair of the lost order to stop before
   the gate closes. This is its price: after a crash, a power failure or a killed process every run that waits for approval has to
   be done again, in all projects. The same happens after closing in order if an order for an active run couldn't be
   written since, also one of the core's own, or if the disk can't be written at that moment. The alternative is a second
   place for orders, reserved in advance. It would keep these runs, but it fails too if the disk can't be written at all, or if the crash comes before the order is written.
7. **A store whose `id` is lost or damaged** leaves its containers running until the operator stops them.
8. **Refused requests from other projects:** whether they need a record of their own, which would be a new kind of data.

## Closure

The gate closes when a throwaway prototype has passed all [cases](../qualification/restore-cases.md)
and the owner has accepted the report. The Rust code has to pass them again.

**Not part of this gate:** a release needs tested restore procedures (REQ-009.9), and restored data must
keep its deletions (REQ-007.9). Without backups the first can't be met. The second isn't met either if
somebody puts back an older copy of the whole store, because that isn't noticed. Both stay MISSING and
block TASK-021 and every release until the owner decides about backups.

Superseded: the [draft](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/UD-4-persistence.md)
with nine retention classes, backups and a separate deletion ledger.
