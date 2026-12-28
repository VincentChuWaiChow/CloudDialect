# Storage cases: TASK-004

Status: **NOT RUN**. The rules are in [UD-4](../decisions/UD-4-persistence.md). A throwaway prototype
with synthetic data is enough; it needs neither a container nor special rights.

Killing a process shows what happens when the core crashes. It says nothing about a power failure:
for that there is only SQLite's documentation and the honesty of the disk.

| Case | What happens | Expected |
|---|---|---|
| STORE-01 | A run goes through all steps | Every step is there once; the chain is valid; `accepted` can be read back |
| STORE-02 | Kill the process before, during and after every transaction and every file operation of UD-4 | Each step is there completely or not at all; no `accepted` without its approval and audit event |
| STORE-03 | Kill it between creating the container and CP-2 | The next start stops the container by its name; the run is `blocked` and its whole reservation charged |
| STORE-04 | Cancel, revoke or exhaust just before acceptance, and just after | The first commit wins; the other one finds a different state |
| STORE-05 | Remove or change an event, remove the last one, change the number in the run's row | Found; the run can't support a decision |
| STORE-06 | Replace the whole database by an older one | **Not found.** The case documents the limit |
| STORE-07 | Disk full in every step, also with a statement after SQLite's own rollback | Nothing half written, no new container; stopping still works |
| STORE-08 | A marker in the worker's stdout, stderr, `error.message` and in a file name | The marker isn't in the database, the audit or a log; a candidate containing it is only in its run's directory |
| STORE-09 | Another project of the same tenant, and another tenant, use known IDs and digests to read, list and delete | Refused without saying whether the object exists; the owner's own access works |
| STORE-10 | Equal content in two projects; one expires | Two files; the other one stays |
| STORE-11 | Clock at 30 and 180 days, just before and after; program off during the deadline | Access refused from the deadline on; files and rows gone after the next start |
| STORE-12 | Kill it between "expired", deletion and "deleted" | The next start finishes the deletion |
| STORE-13 | Files without a row; a row whose file is missing or changed | Deleted; reported as an integrity error |
| STORE-14 | Store a kind of data that isn't in UD-4's table | `[RETENTION_UNCONFIGURED]` |
| STORE-15 | Start a second coordinator | It stops at once and changes nothing |
| STORE-16 | Damaged database, and a hot journal | `[RECOVERY_BLOCKED]` without a repair; the journal is rolled back |
| STORE-17 | A run waits for approval for 30 days | It ends as `blocked` |
| STORE-18 | Two reservations at once for the last part of a budget; restart in between | Only one succeeds, and the restart gives nothing back |

Restoring from a backup isn't tested, because there are no backups. REQ-009.9 stays MISSING.
