# BG-01: is Spec 1 ready to build on?

Status: **OPEN**. Assessed again on 2027-01-02 against the code, after
the owner's [decisions](../../../../.workflow/ultracode/bg01-closure-2026-12-31/decisions.md) of 2026-12-31 to 2027-01-02. TASK-006. REQ-001, REQ-004, REQ-008;
DES-004, DES-008.

For the commit below, points 1, 3 and 5 are decided, and run 53255216339 has shown 2 and 4. The owner
hasn't accepted its report. **Both owner approvals are missing** too, so the gate stays open.

## What was checked

At commit `43b2b5f1161e94a0cec45488189e62813634fbe0`; digests are in
[upstream-compatibility.md](../qualification/upstream-compatibility.md), the raw output of the
[tests](../../../../.workflow/ultracode/bg01-closure-2026-12-31/results/tests-43b2b5f.txt) and the
[report](../../../../.workflow/gvisor-experiment/run-53255216339.json) of the gVisor run are kept. Later commits count as the same only while the Git trees
of the crate and the catalog are the ones recorded there.

| Question | Finding |
|---|---|
| Public Rust API | The [consumer probe](../../../../scripts/verification/execution-isolation/upstream_signatures.rs) compiles as part of the crate's tests. It covers types, fields and signatures, not every public item. |
| Schemas and catalog | Five schemas at 1.0.0, one catalog digest. 26 of the 38 file digests recorded in October no longer match; the new table replaces them. |
| Structural and semantic validation | Implemented; 373 Rust tests pass |
| Conformance | 103 fixtures pass, and 3.2.41 with the network off passed in the [run of all cases on this commit](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53255216339). 3.2.46 (access between projects) belongs to TASK-014 |
| Completeness of evidence | Implemented. `Deferred`, `EvidenceComplete` and `Blocked` are all outcomes, and **none of them accepts anything**. There is no "passed" outcome. |
| Behavioral acceptance | Not in Spec 1. Filling and checking `verification_result` and `test_results` is TASK-015. |
| Spec 1's own tasks | 22 of 26 closed; 16, 21, 22 and 26 are open |

## Rules for the consumer

- Structural success isn't semantic success, and neither is acceptance. Conversions between them don't
  compile.
- `BehavioralResult` can be deserialized and has public fields. The core never reads one from a worker;
  it only builds its own.
- A capability in a manifest is a wish, an approval in a document is a claim, and an extension grants
  nothing.
- The store that the core passes in must know tenant and project. Spec 1 doesn't check that.
- Error texts quote documents. These raw descriptions are transient-only: they may be shown to the
  caller who owns the document, and are never stored, logged or exported.

## Needed to close

| | Open point | Who |
|---|---|---|
| 1 | Fixture 3.2.46 needs a real project store, which is TASK-014, and that waits for this gate. **Decided:** the criterion moved to [TASK-014](../tasks.md) and stays mandatory there. | Settled for BG-01; not yet shown |
| 2 | 3.2.41 with the network off. **Decided:** it is a named case of the [isolation experiment](../qualification/isolation-plan.md#validation-without-network-fixture-3241-of-spec-1). It **passed** in the [run of all cases on this commit](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53255216339): none of the watched calls (`socket`, `connect`, `sendto`, `sendmsg`, `sendmmsg`, `io_uring_setup`), not even a failed one, while the same observer saw all failing attempts of the controls. Not seen: 32-bit calls, and calls before the process was looked at. It ran beside gVisor on one hosted runner, so it says nothing about gVisor's own isolation. | Shown by the run; owner accepts the report |
| 3 | Requirement 11.3 of Spec 1 (operations that a manifest doesn't cover) waits for BG-02, a gate of Spec 3. **Decided:** it isn't part of BG-01, because nothing in Spec 2 uses it; Spec 3 does. Once it is implemented, the public API changes, so Spec 2 has to check its compatibility again. | Settled for BG-01 |
| 4 | Validation could need gigabytes for a small hostile document. **Decided:** Spec 1 gets repaired, and the [limited process](UD-5-budgets.md#accounting) stays mandatory, because many independent errors [still cost much memory](../../../../docs/compatibility-policy.md#documents-from-outside). The repair is merged, and the number of errors gets no limit ([decided on 2027-01-01](../../../../.workflow/ultracode/bg01-closure-2026-12-31/decisions.md)). LIM-08 **passed** in the [run of all cases on this commit](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53255216339): limits on memory and CPU time stopped the validator, what it had said didn't count, and the next document was validated. There a program validates one document again and again and keeps the results, so LIM-08 shows that the limits work, not what a single validation can need. Not tested there: the wall clock. This too ran beside gVisor on one hosted runner. The owner has since [approved](UD-5-budgets.md#results) the 1 GiB of memory and the 20 s of CPU time as limits of version 1, but not the experiment's [tolerances](UD-5-budgets.md#measurement-plan). | Shown by the run; owner accepts the report |
| 5 | The license scan still rejects 20 dependencies ([scan](../../../../.workflow/ultracode/bg01-closure-2026-12-31/results/license-scan-43b2b5f.txt)). **Decided:** that blocks every release (Spec 1, task 26), not this gate. TASK-007 needs a recorded license review before it adds dependencies. | Settled for BG-01 |
| 6 | The five questions of October (result fields, capabilities, verification configuration, catalog override, export locations) are answered in the code. Nobody has signed that off. | Both approvals |

## Closure record required

BG-01 closes when this table is complete for **one** commit. A later change to Spec 1 needs a new check,
and a new approved run of LIM-08 and 3.2.41.

| Entry | Now |
|---|---|
| Commit, crate version, digests of API, schemas and catalog | `43b2b5f1161e94a0cec45488189e62813634fbe0`, [recorded](../qualification/upstream-compatibility.md#identity). The API has no digest of its own; the crate's Git tree stands for it |
| Points 1 to 6 settled | 1, 3 and 5 decided. MISSING: the owner's acceptance of the run for 2 and 4, and point 6 |
| Conformance and consumer tests at that commit | Pass |
| LIM-08 and 3.2.41 at that commit | Pass, report not accepted yet |
| Approval by the owner of Spec 1 | MISSING |
| Approval by the owner of Spec 2 | MISSING |

Superseded: the [inventories of October 2026](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/BG-01-upstream.md)
and the [prerequisite plan](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/BG-01-prerequisite-plan.md).
