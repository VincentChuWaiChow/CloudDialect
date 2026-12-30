# UD-4: SQLite and files on one machine

Status: **OPEN**. The owner [decided](README.md) on 2026-12-28; test evidence is MISSING. TASK-004.
REQ-007, REQ-009, REQ-010; DES-007, DES-009, DES-010.

One coordinator process owns one SQLite database and one directory of files, on a local file system.
It holds a lock file as long as it lives; a second coordinator doesn't start. Only its user may open the
directory (mode 0700). The operator creates the store once; the core never creates a database by itself.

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
as `blocked`, whatever its state. Only a run that waits for approval may go on; it ends as `blocked`
30 days after admission. So no content is older than 60 days, plus the time the program was off.

**Deletion.** From the deadline on, access is refused. The files go at the next daily pass or the next
start, whichever comes first. The audit then says that the content is gone and still names its digest.
If a user deletes a project's data earlier, its active runs are cancelled first; then the same happens
at once. No approval can come in between. The answer names what stays: the audit metadata, who may read
it, and until when (REQ-007.8).
"Deleted" means unlinked, and for the database `secure_delete=ON`. It doesn't mean that a disk can't be
read with special tools.

## Scope

Every key starts with tenant and project, taken from the authenticated caller and never from an ID in
the request. Each run has its own directory, with names chosen by the core. Equal content isn't
shared, not even between projects of one tenant. The only parts of the store that a container sees
are its read-only mounts listed in [UD-1](UD-1-isolation.md#settings).

## Order of events

Every step below is one transaction with `BEGIN IMMEDIATE`. It names the state it expects; if the
state differs, nothing is written. State, audit event and budget always change together.

| Step | In one transaction | Only afterwards |
|---|---|---|
| Admission (CP-0) | Run, attempt, bindings, the whole budget reserved, audit event | |
| Dispatch (CP-1) | The intent, with the name that the container will have | The container is created |
| Work done (CP-2) | Digest of the validated candidate, use of the budget including the validation, cleanup confirmed | Verification may start; it has its own dispatch step |
| Verified (CP-3) | Digest of the observations, result per obligation, use, cleanup confirmed | Approval may be asked for |
| Accepted (CP-4) | Approval, all bindings, policy, budget and cleanup checked again, `accepted` | The caller is told |
| Cancelled, revoked, exhausted | `stopping`; from now on acceptance fails, because it expects another state | The container is stopped, then the terminal state is written |

Whichever is committed first wins. After an unclear error the core reads the row back and never
simply repeats the write.

- **Waiting for approval** is the state `verifying` with recorded results. `committing` is never stored,
  because CP-4 is one transaction.
- **Dispatch and stop exclude each other.** One lock covers the intent and the creation of the container.
  Otherwise a stop in between finds no container, and then one starts for a run that has ended.
- **Stopping doesn't need the database.** Container names follow from tenant, project, run and role, and
  start with `clouddialect-`. An order to stop always stops both containers of the run, whatever its row
  says. So a damaged or changed database never keeps a container alive.
- **If `stopping` can't be written,** the container is stopped anyway, the caller gets an error, and the
  core refuses every further step of this run except stopping it. After a
  restart it no longer knows that, so the caller has to repeat the order.

## Files

- **Write:** a new file in the run's directory, with a random name that is never used again; `fsync` the
  file, its directory and the parent; then commit the row with name and digest. So a row never points to
  a file that isn't complete, and two steps at once can't replace each other's file.
- **Read:** check the digest every time. Missing or different content is `[EVIDENCE_IDENTITY_MISMATCH]`
  and can't support a decision.
- **Expire:** commit "expired", delete the files, `fsync` the directory, commit "deleted".
- **Start:** with the lock held and before any run: stop left-over containers, check the database, end
  runs as described above, finish begun deletions. Files without a row are deleted at the start and by
  the daily pass, unless a step that is still going on writes them.

## Failures

| Event | Behavior |
|---|---|
| Disk full, or any error while writing | `ROLLBACK`, no new container and no acceptance: `[AUDIT_UNAVAILABLE]`. Stopping containers never waits for the disk. SQLite may already have rolled back by itself, so nothing is written until the state has been read back. Deleting needs some space too: below a minimum of free space no run is admitted. The minimum is set together with the real limits. |
| Crash of the core or the machine | SQLite rolls back at the next start. Nobody touches the `-journal` file. An interrupted run ends as `blocked`; if its use is unknown, its whole reservation stays charged. |
| Database damaged (`integrity_check`, `foreign_key_check` or `SQLITE_CORRUPT`) | `[RECOVERY_BLOCKED]`. The core doesn't repair and doesn't start with an empty database by itself. |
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
later event can make the changed rows look valid; its stored state means nothing any more. After 180
days all rows of a run go in one transaction, so no chain is ever cut. It doesn't find an older copy of the whole database, or a
rewrite by somebody who controls the host. Workers can't reach the store at all.

## Closure

The gate closes when a throwaway prototype has passed all [cases](../qualification/restore-cases.md)
and the owner has accepted the report. The Rust code has to pass them again.

**Not part of this gate:** a release needs tested restore procedures (REQ-009.9), and restored data must
keep its deletions (REQ-007.9). Without backups the first can't be met. The second isn't met either if
somebody puts back an older copy of the whole store, because that isn't noticed. Both stay MISSING and
block TASK-021 and every release until the owner decides about backups.

Superseded: the [draft](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/UD-4-persistence.md)
with nine retention classes, backups and a separate deletion ledger.
