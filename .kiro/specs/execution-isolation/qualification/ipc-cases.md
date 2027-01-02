# Protocol cases: TASK-002

Status: **IPC-01 to IPC-19 pass in the prototype; IPC-20 [passed in two runs](isolation-plan.md#runs).** Both reports wait
for the owner. The vectors below are also checked against the schema of
[UD-2](../decisions/UD-2-ipc.md) by
[test_offline_proposals.py](../../../../scripts/verification/execution-isolation/test_offline_proposals.py).
That shows only that the draft is consistent.

## Messages

<!-- offline-proposal: ipc-vectors -->
```json
[
  {"id": "request", "valid": true, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "worker.execute", "params": {"protocol": "clouddialect-worker/1", "operation": "replace-client"}}},
  {"id": "success", "valid": true, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": "e30="}}},
  {"id": "success-empty-output", "valid": true, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": ""}}},
  {"id": "error", "valid": true, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "error": {"code": 1, "message": "failed", "data": {"protocol": "clouddialect-worker/1"}}}},
  {"id": "request-verify", "valid": true, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "worker.verify", "params": {"protocol": "clouddialect-worker/1", "operation": "oooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooo"}}},
  {"id": "request-long-operation", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "worker.execute", "params": {"protocol": "clouddialect-worker/1", "operation": "ooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooooo"}}},
  {"id": "error-longest-message", "valid": true, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "error": {"code": 1, "message": "mmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmm", "data": {"protocol": "clouddialect-worker/1"}}}},
  {"id": "error-long-message", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "error": {"code": 1, "message": "mmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmm", "data": {"protocol": "clouddialect-worker/1"}}}},
  {"id": "request-other-version", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "worker.execute", "params": {"protocol": "clouddialect-worker/2", "operation": "replace-client"}}},
  {"id": "request-other-method", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "core.tool", "params": {"protocol": "clouddialect-worker/1", "operation": "replace-client"}}},
  {"id": "request-without-id", "valid": false, "message": {"jsonrpc": "2.0", "method": "worker.execute", "params": {"protocol": "clouddialect-worker/1", "operation": "replace-client"}}},
  {"id": "request-asks-for-network", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "worker.execute", "params": {"protocol": "clouddialect-worker/1", "operation": "replace-client", "network": true}}},
  {"id": "request-empty-operation", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "method": "worker.execute", "params": {"protocol": "clouddialect-worker/1", "operation": ""}}},
  {"id": "success-without-version", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"output": "e30="}}},
  {"id": "success-other-version", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/2", "output": "e30="}}},
  {"id": "success-top-level-version", "valid": false, "message": {"jsonrpc": "2.0", "protocol": "clouddialect-worker/1", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": "e30="}}},
  {"id": "success-not-base64", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": "{}"}}},
  {"id": "success-claims-acceptance", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": "e30=", "accepted": true}}},
  {"id": "success-array-as-object", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": ["clouddialect-worker/1", "e30="]}},
  {"id": "result-and-error", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": ""}, "error": {"code": 1, "message": "failed", "data": {"protocol": "clouddialect-worker/1"}}}},
  {"id": "error-without-version", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "error": {"code": 1, "message": "failed"}}},
  {"id": "error-unknown-code", "valid": false, "message": {"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "error": {"code": 0, "message": "ok", "data": {"protocol": "clouddialect-worker/1"}}}},
  {"id": "null-id", "valid": false, "message": {"jsonrpc": "2.0", "id": null, "result": {"protocol": "clouddialect-worker/1", "output": ""}}},
  {"id": "numeric-id", "valid": false, "message": {"jsonrpc": "2.0", "id": 1, "result": {"protocol": "clouddialect-worker/1", "output": ""}}},
  {"id": "batch", "valid": false, "message": [{"jsonrpc": "2.0", "id": "00000000-0000-4000-8000-000000000001", "result": {"protocol": "clouddialect-worker/1", "output": ""}}]}
]
```

## Bytes and behavior

"Rejected" means `[PROTOCOL_VIOLATION]`, the container is gone, and nothing of the answer was used or
stored.

| Case | What the worker does | Expected |
|---|---|---|
| IPC-01 | Answers correctly and ends with status 0 | The core has a result, which still isn't accepted |
| IPC-02 | Duplicate member at each of the three levels | Rejected |
| IPC-03 | Broken UTF-8, a byte order mark, `NaN`, half a message | Rejected |
| IPC-04 | Two answers, or an answer and one more byte that isn't JSON whitespace | Rejected |
| IPC-05 | Nothing on stdout | Rejected |
| IPC-06 | Correct answer with another `id`, for example from an earlier container | Rejected; two containers never get the same `id` |
| IPC-07 | Unsupported version together with another `id` and an unknown member | Rejected; the core's internal reason names the version |
| IPC-08 | Image without a supported version in the operator's list; an `operation` that is empty or has 129 characters | No container starts |
| IPC-09 | Correct answer, status other than 0, or killed by a signal | Attempt failed |
| IPC-10 | 100,000 nested arrays, or a member name of 1 MB | Rejected without deep recursion, and with at most 16 MiB more memory than IPC-01 |
| IPC-11 | Stdout, stderr and both together at the output limit, and one byte beyond; the same divided over worker and verifier | At the limit: goes on. Beyond: `[BUDGET_EXHAUSTED]` |
| IPC-12 | Never reads stdin, or closes it early | No deadlock; ends by the wall clock, or is rejected if the request couldn't be written completely |
| IPC-13 | Fills stderr before it reads stdin | No deadlock |
| IPC-14 | A child keeps stdout open after the parent has ended | The core stops the rest at once and reads to the end of file; a correct answer counts as in IPC-01 |
| IPC-15 | Correct answer, but the run was cancelled first | No result; `cancelled` |
| IPC-16 | Correct answer, but cleanup isn't confirmed | `[CLEANUP_UNCONFIRMED]`, no result |
| IPC-17 | Writes a log line to stdout before the answer | Rejected |
| IPC-18 | Writes a marker to stderr and into `error.message` | The marker is in no log, database, report or Docker directory |
| IPC-19 | Answer says "accepted", "approved" or status "pass" in its output | No influence on acceptance |
| IPC-20 | IPC-01, 05, 11 and 14 through Docker with gVisor, log driver `none` | As above; belongs to the [isolation experiment](isolation-plan.md) |

## Report

Prototype: [ipc_prototype.py](../../../../scripts/verification/execution-isolation/ipc_prototype.py),
Python standard library only. Run on 2026-12-30 with Python 3.13 on Linux 6.18:

```sh
rtk proxy python3 scripts/verification/execution-isolation/test_ipc_prototype.py
```

**Result:** the messages above and IPC-01 to IPC-19 pass, also with twelve runs at the same time. To see
whether the tests notice a mistake, 31 defects were put into the prototype one at a time. With each one
the tests fail or hang.

**What it changed in UD-2:** the limit of 4 KiB for a request is gone, because no valid request can reach
it. A cancellation during the cleanup now counts explicitly.

**For the Rust code**, from mistakes made here:

- Check for a cancellation once more after the cleanup.
- If a stream has no end of file after the stop, a process survived: `[CLEANUP_UNCONFIRMED]`.
- Reap orphans. A zombie keeps its process group alive, and process 1 of a container may not reap it.
- Look at each byte only once. A search for the end of a string that starts again at every quote takes
  quadratic time on hostile input.

**What it doesn't show:** the workers are ordinary processes, stopped as a process group. A process that
leaves the group escapes, and is noticed only if it keeps a stream open; the cgroup of UD-1 has to catch it
(ISO-04). Docker's own handling of the streams is IPC-20.
