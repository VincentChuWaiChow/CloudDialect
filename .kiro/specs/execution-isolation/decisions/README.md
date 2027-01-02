# Five decisions for Spec 2

**The owner accepted all five on 2026-12-28.** Accepted means chosen, not proved: every gate is still
open. The records behind the links hold the rules; nothing older than them counts.

| | Question | Decision | Not chosen | What it costs |
|---|---|---|---|---|
| 1 | [How is untrusted code locked in?](UD-1-isolation.md) | In a Docker container with gVisor and without network. Linux only, no KVM needed. | **Firecracker:** needs KVM, and no free machine offers that reliably. **Docker alone:** the code talks to the host's kernel directly. | No hardware isolation, unlike a virtual machine. |
| 2 | [How do core and worker talk?](UD-2-ipc.md) | One JSON-RPC request in, one answer out, each with a version number, over stdin and stdout. To stop a worker, kill its container. | **Handshake, tool calls and cancel message:** more states, no use yet. **HTTP:** opens a port. | A worker can't ask for anything while it runs. A candidate has to be smaller than about 780 KB. |
| 3 | [How does a worker get credentials?](UD-3-credentials.md) | It gets none. | **A broker** that makes the cloud calls for the worker. **Files or environment variables:** the worker could copy the secret. | Spec 3 can claim "tested locally", but not "tested with real OSS and S3". |
| 4 | [Where is state kept, and for how long?](UD-4-persistence.md) | In SQLite and files on one machine. A run's data is deleted 30 days after it ends, its audit log after 180. No caches, no backups. | **PostgreSQL on a server:** doesn't work offline. **Nine retention rules.** | A broken disk loses the history. A release needs tested restores, and so a decision about backups. |
| 5 | [How much may a run use?](UD-5-budgets.md) | For the experiments: 1 CPU, 1 GiB memory, 256 host tasks (gVisor's own count too), 30 seconds, 64 MiB workspace, 1 MiB output, 1 attempt, 15 seconds to clean up. Measured, and kept on 2027-01-02 as the limits of version 1, with 20 seconds of CPU time. Input: 32 MiB and 10,000 files. | **Real limits now:** guesses, but the requirements ask for measured values. | A second approval. |

## When a gate closes

A gate closes when its cases have passed **and** the owner has accepted the report. Passing tests alone
or approval alone don't close it.

The cases run in a [qualification experiment](../qualification/isolation-plan.md#what-the-experiment-is):
throwaway code outside the production crate, with synthetic input. It may run before the gates close,
because it produces their evidence. The engine (TASK-007 and later) may not. A closed gate lets
implementation start; it doesn't make any environment supported.

| Gate | Requirements | Enforced by | Cases | Evidence needed | Now |
|---|---|---|---|---|---|
| UD-1 | REQ-001, REQ-002, REQ-005, REQ-008 | Settings of the container, compared from the host before the start; `cgroup.kill` | ISO-00 to ISO-09, ISO-12, LIM-00 | Accepted report of an approved run | OPEN, [all passed in two runs](../qualification/isolation-plan.md#runs); the report waits for the owner |
| UD-2 | REQ-001, REQ-003, REQ-006, REQ-010 | Strict reader in the core; nothing is used before cleanup is confirmed | Schema vectors, IPC-01 to IPC-20 | Accepted report of the prototype | OPEN, [report](../qualification/ipc-cases.md#report) and [IPC-20](../qualification/isolation-plan.md#runs) wait for the owner |
| UD-3 | REQ-004, REQ-005, REQ-006, REQ-010 | Environment allowlist, no network, core refuses cloud operations | CRED-01 to CRED-06, CRED-08 | Same run as UD-1 | OPEN, [all passed in two runs](../qualification/isolation-plan.md#runs); the report waits for the owner |
| UD-4 | REQ-007, REQ-009, REQ-010 | One transaction per step, scoped keys, digests, locked directory | STORE-01 to STORE-52 | Accepted report of the prototype | OPEN, first report rejected; the [revised one](../qualification/restore-cases.md#report) waits for the owner |
| UD-5 | REQ-001, REQ-003, REQ-010 | cgroup limits of the run; core for CPU time, wall clock and output | LIM-00 to LIM-08, W0 to W2 | Accepted reports of the measurements; real limits and a ceiling for the input, approved by the owner | OPEN, [measured once, limits approved](UD-5-budgets.md#results); the reports and a ceiling for the verifier's test programs wait for the owner |
| [BG-01](BG-01-upstream.md) | REQ-001, REQ-004, REQ-008 | Types and validators of Spec 1 | Listed there | Listed there | OPEN |

ISO-10, ISO-11 and CRED-07 need the engine and belong to no gate. The engine has to pass every case
again; the [tasks](../tasks.md) say which one where.

## Criteria about things that version 1 doesn't have

They stay in force. Their test is that the feature is refused or absent; it isn't "not applicable".

| Criteria | Version 1 |
|---|---|
| 2.5, 3.2, 6.6 (network, external calls, model routes) | No way to authorize one exists; every request for one is denied |
| 5.3, 5.5, 5.6, 5.7 (use of credentials) | An operation that needs a credential is refused before launch |
| 6.3 (asking for more rights) | If a document asks in a field that the core reads, `[UNTRUSTED_AUTHORITY_REQUEST]`. Other text is data and never read as a request. A malformed message is `[PROTOCOL_VIOLATION]` before its meaning counts |
| 6.2 (tool calls) | The protocol has no message for one; anything else is `[PROTOCOL_VIOLATION]` |
| 6.5 (data leaving the project) | The core sends nothing out |
| 6.7 (routing and egress policy) | The run's recorded policy revision says: no route, nothing leaves |
| 6.8 (attacks through tool requests) | None exists; file names, test output, diagnostics and every field of an answer are attacked instead |
| 7.3, 7.5 (caches) | No cache and no index is created |
| 3.9, 10.5 (retries) | The second attempt is refused. Real retries need a profile with more than one attempt, and new tests |
| 7.9, 9.9 (restore) | Nothing is backed up. Single files that are put back are refused, but an older copy of the whole store isn't noticed. **Neither criterion is met, and both block every release** |

## Waiting for the owner

**Before another gVisor run**

1. The run itself, for one exact commit, and the three
   [tolerances](UD-5-budgets.md#measurement-plan) for it. They were approved for
   [three runs](../qualification/isolation-plan.md#runs), which used those approvals up.

**Before implementation starts**

2. Whether results from GitHub's free runner are enough to start. Which host will be supported can wait
   until TASK-020.
3. ISO-09 b [ended with "not solved"](../qualification/isolation-plan.md#runs): whether the engine is still
   worth building, because no obligation about side effects, such as S3 calls, can be accepted.
4. The reports of the [runs](../qualification/isolation-plan.md#runs), a ceiling for the verifier's test programs
   ([UD-5](UD-5-budgets.md#closure)), and the two parsing limits of
   [UD-2](UD-2-ipc.md#limits).
5. Who callers and approvers are and how the core recognizes them (REQ-007.1, REQ-008.8), and whose
   signatures on packs count, in which format (REQ-004.7). No record decides that yet.
6. The open points and both approvals of [BG-01](BG-01-upstream.md#needed-to-close).

**Before any release**

7. Backups (REQ-007.9, REQ-009.9).
